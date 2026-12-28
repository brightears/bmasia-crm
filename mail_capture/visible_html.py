"""Which text of an HTML mail a reader does not see.

``parse.html_to_text`` tells a ``Hidden`` about every tag, in order, and leaves out the text while
``now`` is true. Text can be hidden with the ``hidden`` attribute, an inline style or a rule in the
mail's own <style>: not displayed, invisible, zero size, moved off the page, or in the colour of its
background. Size, colour and visibility can be set back further inside, as newsletters do.

It is a careful reading of simple CSS, not a browser: of a selector only its last part counts, and
rules inside @media are left out. Linear: the depth and the number of rules are bounded.
"""
import html
import re
from dataclasses import dataclass, replace

MAX_DEPTH = 300
MAX_RULES = 500
MAX_TAG = 10_000

_VOID = frozenset('area base br col embed hr img input link meta source track wbr'.split())
_CLOSED_BY_ITS_LIKE = frozenset('p li td th tr dt dd option'.split())
_ENDS_A_PARAGRAPH = frozenset('div table ul ol dl h1 h2 h3 h4 h5 h6 blockquote pre hr form section article'.split())
_FORMATTING = frozenset('a b big code em font i nobr s small span strike strong tt u'.split())
_ATTRIBUTE = re.compile(r"""([a-z_:][-a-z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?""", re.IGNORECASE)
_STYLE = re.compile(r'<style\b[^<>]*>', re.IGNORECASE)
_STYLE_END = re.compile(r'</style', re.IGNORECASE)
_LAST_PART = re.compile(r'([a-z][a-z0-9]*)?(?:([.#])([-\w]+))?(?:\.[-\w]+)*$', re.IGNORECASE)
_NUMBER = re.compile(r'(-?(?:\d+\.?\d*|\.\d+))\s*(px|pt|em|rem|%|vw|vh|ex|ch|cm|mm|in)?$')
_FONT_SIZE = re.compile(r'(?:^|\s)(\.?\d[\d.]*(?:px|pt|em|rem|%)?)(?:\s*/|\s)')
_NAMED = {'white': '#ffffff', 'black': '#000000'}
_CLIPS = ('overflow', 'overflow-x', 'overflow-y')
_SIZES = ('height', 'max-height', 'width', 'max-width')
_PLACES = ('text-indent', 'left', 'top', 'right', 'margin-left', 'margin-top')
_USED = frozenset({'display', 'opacity', 'visibility', 'font', 'font-size', 'color', 'background', 'background-color',
                   'background-image', 'clip', 'clip-path', 'transform', *_CLIPS, *_SIZES, *_PLACES})


def _number(value):
    """(number, unit), or (None, '') for anything else."""
    found = _NUMBER.match(value)
    return (float(found[1]), found[2] or '') if found else (None, '')


def _colour(value):
    value = _NAMED.get(value, value)
    if re.fullmatch('#[0-9a-f]{3}', value):
        value = '#' + ''.join(2 * digit for digit in value[1:])
    found = re.fullmatch(r'rgba?\((\d{1,3})[ ,]+(\d{1,3})[ ,]+(\d{1,3})(?:[ ,/]+([\d.]+)%?)?\)', value)
    if found:
        if found[4] is not None and float(found[4].strip('.') or 0) == 0:
            return 'transparent'
        value = '#' + ''.join(f'{min(int(part), 255):02x}' for part in found.group(1, 2, 3))
    return value


def _declarations(style):
    """{property: value}, lower-case; the last one wins, unless an earlier one is !important."""
    style = re.sub(r'\\([0-9a-f]{1,6})\s?', lambda m: chr(int(m[1], 16)) if int(m[1], 16) < 0x110000 else '', style,
                   flags=re.IGNORECASE)
    found, important = {}, set()
    for part in _without_comments(style).split(';'):
        name, colon, value = part.partition(':')
        name, value = name.strip().lower(), value.strip().lower()
        strong = value.endswith('!important') or value.endswith('! important')
        if not colon or name not in _USED or (name in important and not strong):
            continue
        if strong:
            important.add(name)
        found[name] = value.rpartition('!')[0].strip() if strong else value
    return found


def _without_comments(css):
    kept, at = [], 0
    while True:
        start = css.find('/*', at)
        if start == -1:
            return ''.join([*kept, css[at:]])
        kept.append(css[at:start])
        end = css.find('*/', start + 2)
        if end == -1:
            return ''.join(kept)
        at = end + 2


def _rules(value):
    """{'.name' | '#name' | 'tag': declarations} from the <style> blocks, without what stands in an @ rule."""
    rules, at, seen = {}, 0, 0
    while seen < MAX_RULES:
        found = _STYLE.search(value, at)
        if not found:
            break
        end = _STYLE_END.search(value, found.end())
        at = end.start() if end else len(value)
        css = _without_comments(value[found.end():at].replace('<!--', '').replace('-->', ''))
        depth, start, selector = 0, 0, ''
        for brace in re.finditer(r'[{}]', css):
            if brace[0] == '{':
                depth += 1
                if depth == 1:
                    selector, start = css[start:brace.start()].strip(), brace.end()
            elif depth:
                depth -= 1
                if depth:
                    continue
                seen += 1
                if seen > MAX_RULES:
                    break
                if not selector.startswith('@'):
                    declared = _declarations(css[start:brace.start()])
                    for one in selector.split(',')[:50]:
                        last = _LAST_PART.search(one.strip()[-200:])
                        key = f'{last[2]}{last[3]}' if last and last[2] else (last[1] or '').lower() if last else ''
                        if key and declared:
                            rules.setdefault(key, {}).update(declared)
                start = brace.end()
            else:  # a stray closing brace
                start = brace.end()
    return rules


@dataclass(frozen=True)
class _Look:
    """How text looks at one place, inherited from the element around it."""
    gone: bool = False       # nothing inside can bring it back
    invisible: bool = False
    tiny: bool = False
    colour: str = ''
    background: str = '#ffffff'  # '' when it cannot be told, for example a picture

    @property
    def hidden(self):
        return (self.gone or self.invisible or self.tiny or self.colour == 'transparent'
                or bool(self.colour) and self.colour == self.background)


def _is_gone(css):
    if css.get('display') == 'none' or _number(css.get('opacity', ''))[0] == 0:
        return True
    if any('hidden' in css.get(name, '') or 'clip' in css.get(name, '') for name in _CLIPS):
        if any(_number(css.get(name, ''))[0] == 0 for name in _SIZES):
            return True
    for name in _PLACES:
        number, unit = _number(css.get(name, ''))
        if number is not None and number <= (-50 if unit in ('em', 'rem') else -500):
            return True
    return (css.get('clip', '').replace(' ', '').startswith(('rect(0', 'rect(1px,1px'))
            or re.match(r'inset\((?:50|100)%', css.get('clip-path', '')) is not None
            or re.search(r'scale\(0(?:\.0*)?[,)]', css.get('transform', '')) is not None)


def _tiny(value, before):
    number, unit = _number(value)
    if number is None:
        return before if value in ('', 'inherit', 'smaller', 'larger') else False
    if unit in ('em', '%'):
        return before or number == 0
    return number <= 2 if unit in ('px', 'pt') else number == 0


def _look(around, name, css, attributes):
    size = css.get('font-size')
    if size is None and 'font' in css:
        found = _FONT_SIZE.search(css['font'] + ' ')
        size = found[1] if found else None
    invisible = around.invisible
    if css.get('visibility') in ('hidden', 'collapse'):
        invisible = True
    elif css.get('visibility') in ('visible', 'initial'):
        invisible = False
    colour = _colour(css.get('color', '') or attributes.get('color', '').strip().lower())
    background = around.background
    given = css.get('background-color') or css.get('background') or attributes.get('bgcolor', '').strip().lower()
    if 'background-image' in css or 'background' in attributes:
        background = ''
    elif given and given not in ('transparent', 'none', 'inherit', 'initial'):
        given = _colour(given)
        background = given if re.fullmatch('#[0-9a-f]{6}|[a-z]+', given) else ''
    return replace(
        around, gone=around.gone or name == 'template' or 'hidden' in attributes or _is_gone(css), invisible=invisible,
        tiny=around.tiny if size is None else _tiny(size, around.tiny),
        colour=around.colour if colour in ('', 'inherit') else colour, background=background)


class Hidden:
    """Follows the open elements. ``now`` says whether text at this place is hidden."""

    def __init__(self, value):
        self.rules = _rules(value)
        self.open = []    # (tag, how text looks inside it)
        self.count = {}
        self.too_deep = False

    @property
    def look(self):
        return self.open[-1][1] if self.open else _Look()

    @property
    def now(self):
        return self.look.hidden

    def _pop(self):
        name, _ = self.open.pop()
        self.count[name] -= 1

    def start(self, name, tag):
        """An opening tag; ``tag`` is its whole text without the angle brackets."""
        if name in _VOID:
            return
        if self.open and (name in _CLOSED_BY_ITS_LIKE and self.open[-1][0] == name
                          or name in _ENDS_A_PARAGRAPH and self.open[-1][0] == 'p'):
            self._pop()
        if len(self.open) >= MAX_DEPTH:
            self.too_deep = True
            return
        attributes = {}
        for found in _ATTRIBUTE.finditer(tag[:MAX_TAG], len(name)):
            attributes.setdefault(found[1].lower(), html.unescape(found[2] or found[3] or found[4] or ''))
        css = dict(self.rules.get(name, {}))
        for one in attributes.get('class', '').split()[:20]:
            css.update(self.rules.get(f'.{one}', {}))
        css.update(self.rules.get(f"#{attributes.get('id', '').strip()}", {}))
        css.update(_declarations(attributes.get('style', '')))
        self.open.append((name, _look(self.look, name, css, attributes)))
        self.count[name] = self.count.get(name, 0) + 1

    def end(self, name):
        """A closing tag. A stray one, or a </b> inside a <div> that is still open, ends nothing."""
        if not self.count.get(name):
            return
        if name in _FORMATTING:
            for tag, _ in reversed(self.open):
                if tag == name:
                    break
                if tag not in _FORMATTING:
                    return
        while self.open[-1][0] != name:
            self._pop()
        self._pop()
