"""The language model behind a small interface.

``MailModel.read`` takes the fixed instructions, one message as text and a JSON schema, and
returns data. The model has no tools and nothing it returns is run. The reader knows only
``Answer`` and ``ModelProblem``; tests use a fake with the same two methods.

``ClaudeModel`` calls the Claude API. Prices are in US dollars per million tokens, read on
28 December 2026 from https://platform.claude.com/docs/en/about-claude/pricing. A model that is
not in ``PRICES`` cannot be used, because its cost could not be limited.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import ROUND_UP, Decimal
from typing import Protocol

PRICES = {  # model: (input, output)
    'claude-opus-5-6': (Decimal('4'), Decimal('20')),
    'claude-opus-5-5': (Decimal('4'), Decimal('20')),
    'claude-sonnet-5-6': (Decimal('2'), Decimal('10')),
    'claude-haiku-5-5': (Decimal('0.10'), Decimal('0.50')),  # prompts up to 100,000 tokens; ours are far below
}
REGIONS = {'global': Decimal('1'), 'us': Decimal('1.1')}  # where the model runs: price factor
MAX_OUTPUT_TOKENS = 6000  # the model's thinking counts too
_OVERHEAD_TOKENS = 1000
_SMALLEST = Decimal('0.000001')
API_URL = 'https://api.anthropic.com'
_TALKATIVE = ('anthropic', 'httpx', 'httpx2', 'httpcore', 'httpcore2')
_STOPS = {'refusal': 'refusal', 'max_tokens': 'cut_off', 'schema_enforcement_failed': 'schema_failed'}


@dataclass(frozen=True)
class Answer:
    data: object
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = Decimal(0)


class ModelProblem(Exception):
    """No usable answer. Holds a code only, never the text of the error or of the mail.

    ``cost``     what it cost; None when that is not known (then the reserved amount counts).
    ``stop``     the next message would fail as well, so the run ends.
    ``attempt``  whether it counts as an attempt for this message.
    ``unsure``   the service, our account or only this message can be the reason. No attempt is counted yet;
                 the next messages show which it was (runner._Run._unsure).
    """

    def __init__(self, code, *, input_tokens=0, output_tokens=0, cost=Decimal(0), stop=False, attempt=True,
                 unsure=False):
        super().__init__(code)
        self.code, self.stop, self.attempt, self.unsure = code, stop, attempt and not unsure, unsure
        self.input_tokens, self.output_tokens, self.cost = input_tokens, output_tokens, cost


class MailModel(Protocol):
    def highest_cost(self, system: str, text: str, schema: dict) -> Decimal: ...

    def read(self, system: str, text: str, schema: dict) -> Answer: ...


def price(model, region, input_tokens, output_tokens) -> Decimal:
    into, out = PRICES[model]
    cost = (into * input_tokens + out * output_tokens) * REGIONS[region] / 1_000_000
    return cost.quantize(_SMALLEST, rounding=ROUND_UP)


def highest_cost(model, region, system, text, schema) -> Decimal:
    """What one call can cost at most. A token is at least one byte of the text."""
    size = len(system.encode()) + len(text.encode()) + len(json.dumps(schema).encode())
    return price(model, region, size + _OVERHEAD_TOKENS, MAX_OUTPUT_TOKENS)


class ClaudeModel:
    def __init__(self, model, api_key, region, timeout, http_client=None):
        import anthropic

        self.model, self.region = model, region
        # At DEBUG these write whole requests, mail text included, into the log. The settings pin them too;
        # ANTHROPIC_LOG=debug in the environment undoes that when the package is imported, so again here.
        for name in _TALKATIVE:
            logging.getLogger(name).setLevel(logging.WARNING)
        # The address is fixed so that no environment variable can send mail elsewhere. No automatic
        # second try: a later run tries again, so the cost of one message stays known.
        self._client = anthropic.Anthropic(api_key=api_key, base_url=API_URL, timeout=float(timeout), max_retries=0,
                                           http_client=http_client)

    def highest_cost(self, system, text, schema):
        return highest_cost(self.model, self.region, system, text, schema)

    def read(self, system, text, schema):
        import anthropic

        try:
            # No fallback to another model when this one refuses: mail goes only to the approved model.
            reply = self._client.messages.create(
                model=self.model, max_tokens=MAX_OUTPUT_TOKENS, system=system, inference_geo=self.region,
                messages=[{'role': 'user', 'content': text}],
                output_config={'effort': 'medium', 'format': {'type': 'json_schema', 'schema': schema}},
            )
        except anthropic.APITimeoutError:
            raise ModelProblem('timeout', cost=None) from None
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError):
            raise ModelProblem('key_or_model_refused', stop=True, attempt=False) from None
        except anthropic.RateLimitError:
            raise ModelProblem('rate_limited', stop=True, attempt=False) from None
        except anthropic.APIStatusError as error:
            if error.status_code >= 500 or error.status_code in (408, 409):
                raise ModelProblem('service_unavailable', cost=None, unsure=True) from None
            if error.status_code == 402:
                raise ModelProblem('billing', stop=True, attempt=False) from None
            if error.status_code == 400:
                # A spend limit we set ourselves, or an account that lacks a setting, answers 400 with the same
                # error type as a request that is wrong. Only the wording differs, and that can change.
                raise ModelProblem('request_refused', unsure=True) from None
            raise ModelProblem('request_not_accepted') from None  # 413, 422: this message
        except anthropic.APIConnectionError:
            raise ModelProblem('no_connection', cost=None, stop=True, attempt=False) from None
        except anthropic.APIError:
            raise ModelProblem('unreadable_reply', cost=None) from None
        return self._answer(reply)

    def _answer(self, reply):
        usage = reply.usage
        tokens_in = (usage.input_tokens + (usage.cache_creation_input_tokens or 0)
                     + (usage.cache_read_input_tokens or 0))
        used = {'input_tokens': tokens_in, 'output_tokens': usage.output_tokens,
                'cost': price(self.model, self.region, tokens_in, usage.output_tokens)}
        if reply.stop_reason != 'end_turn':
            raise ModelProblem(_STOPS.get(reply.stop_reason, 'unexpected_stop'), **used)
        texts = [block.text for block in reply.content if block.type == 'text']
        try:
            return Answer(json.loads(texts[-1]), **used)
        except (IndexError, ValueError):
            raise ModelProblem('not_json', **used) from None
