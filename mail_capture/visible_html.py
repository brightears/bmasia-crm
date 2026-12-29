"""Which text of an HTML mail a reader does not see, and where that cannot be told.

``parse.html_to_text`` tells a ``Hidden`` about every tag, in order. It leaves out the text while ``now``
is true, and says that the styling is unclear when it kept text while ``unsure`` was true. Text can be
hidden with the ``hidden`` attribute, an inline style or a rule in the mail's own <style>: not displayed,
invisible, zero size, moved off the page, or in the colour of its background. Size, colour and visibility
can be set back further inside, as newsletters do.

It is a careful reading of simple CSS, not a browser, and does not try to know every way of hiding text.
What it knows to be harmless passes; everything else (an unknown property, a value it cannot read, @media,
a selector of several parts) makes the text around it unsure, and a person then looks at what came of it.

Every value is cut to a length before a pattern sees it; depth, rules and tags are bounded too.
"""
import html
import re
from dataclasses import dataclass, replace

MAX_DEPTH = 300
MAX_RULES = 1000
MAX_TAG = 10_000
MAX_VALUE = 200
MAX_CLASSES = 20

_VOID = frozenset('area base br col embed hr img input link meta source track wbr'.split())
_CLOSED_BY_ITS_LIKE = frozenset('p li td th tr dt dd option'.split())
_ENDS_A_PARAGRAPH = frozenset('div table ul ol dl h1 h2 h3 h4 h5 h6 blockquote pre hr form section article'.split())
_FORMATTING = frozenset('a b big code em font i nobr s small span strike strong tt u'.split())
_REOPENED = _FORMATTING - {'span'}  # a browser goes on with these after the element around them has ended
_TABLE = frozenset('table caption thead tbody tfoot tr td th'.split())
_WALL = frozenset('table caption td th object marquee template'.split())  # no other closing tag reaches past these
_ODD = frozenset('details dialog noscript select datalist textarea iframe object svg math marquee audio video canvas '
                 'noframes noembed plaintext xmp frameset button applet'.split())
_ATTRIBUTE = re.compile(r"""([a-z_:][-a-z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?""", re.IGNORECASE | re.ASCII)
_SELECTOR = re.compile(r'(\*|[a-z][a-z0-9]*)?((?:[.#][-\w]+)*)(:link)?', re.IGNORECASE)
_STATE = re.compile(r':(?:hover|active|focus|visited)$', re.IGNORECASE)
_NUMBER = re.compile(r'([+-]?(?:\d{1,7}(?:\.\d{0,20})?|\.\d{1,20})) ?(px|pt|em|rem|%|vw|vh|ex|ch|cm|mm|in)?', re.ASCII)
_RGB = re.compile(r'rgba?\( ?(\d{1,3})[ ,]+(\d{1,3})[ ,]+(\d{1,3})(?:[ ,/]+(\d{0,3}\.\d{1,20}|\d{1,3})(%)?)? ?\)', re.ASCII)
_FONT = re.compile(r'(?:^|\s)(0|(?:\d{1,7}(?:\.\d{0,20})?|\.\d{1,20})(?:px|pt|em|rem|%))(?: ?/ ?([^ ]+))?(?=\s)', re.ASCII)

_NAMED = {
    'white': '#ffffff', 'black': '#000000', 'windowtext': '#000000', 'auto': '#000000', 'red': '#ff0000', 'green': '#008000',
    'blue': '#0000ff', 'navy': '#000080', 'gray': '#808080', 'grey': '#808080', 'dimgray': '#696969', 'silver': '#c0c0c0',
    'maroon': '#800000', 'purple': '#800080', 'teal': '#008080', 'olive': '#808000', 'orange': '#ffa500', 'yellow': '#ffff00',
    'darkblue': '#00008b', 'darkgreen': '#006400', 'darkred': '#8b0000', 'window': '#ffffff',
}
_KEYWORD_SIZES = {'xx-small': 9, 'x-small': 10, 'small': 13, 'medium': 16, 'large': 18, 'x-large': 24, 'xx-large': 32,
                  'initial': 16}
_PIXELS = {'px': 1, 'pt': 4 / 3, 'cm': 37.8, 'mm': 3.78, 'in': 96, 'em': 16, 'rem': 16, 'ex': 8, 'ch': 8, '': 1}
_CLIPS = ('overflow', 'overflow-x', 'overflow-y')
_SIZES = ('height', 'max-height', 'width', 'max-width')
_PLACES = ('text-indent', 'left', 'top', 'right', 'bottom', 'margin-left', 'margin-top', 'margin-right', 'margin-bottom')
_AS_IT_IS = frozenset({'', 'auto', 'none', 'normal', 'inherit', 'initial', 'unset', 'static', 'visible'})
_SHOWN_AS = _AS_IT_IS - {'none'} | frozenset(
    'block inline inline-block list-item table inline-table table-row table-cell table-row-group table-header-group '
    'table-footer-group table-caption table-column table-column-group flex inline-flex grid inline-grid'.split())
_USED = frozenset({'display', 'opacity', 'visibility', 'font', 'font-size', 'color', 'background', 'background-color',
                   'background-image', 'clip', 'clip-path', 'transform', 'position', 'z-index', 'line-height',
                   'letter-spacing', 'word-spacing', 'margin', *_CLIPS, *_SIZES, *_PLACES})
# Change how text looks, never whether it can be read. mso-* counts as harmless too, except mso-hide.
_HARMLESS = frozenset(
    'font-family font-weight font-style font-variant font-variant-caps font-variant-ligatures font-variant-east-asian '
    'font-variant-numeric font-variant-alternates font-variant-position font-variant-emoji font-stretch font-kerning '
    'font-optical-sizing font-size-adjust font-feature-settings font-variation-settings font-language-override text-align '
    'text-align-last text-decoration text-decoration-line text-decoration-style text-decoration-color '
    'text-decoration-thickness text-decoration-skip-ink text-underline-offset text-underline text-transform text-justify '
    'text-justify-trim text-autospace text-kashida text-overflow text-rendering text-size-adjust text-wrap text-wrap-mode '
    'padding padding-top padding-right padding-bottom padding-left padding-inline-start border border-top border-right '
    'border-bottom border-left border-color border-style border-width border-top-width border-right-width '
    'border-bottom-width border-left-width border-top-color border-right-color border-bottom-color border-left-color '
    'border-top-style border-right-style border-bottom-style border-left-style border-image border-collapse border-spacing '
    'border-radius box-shadow box-sizing outline vertical-align white-space white-space-collapse word-break word-wrap '
    'overflow-wrap line-break hyphens direction list-style list-style-type list-style-position list-style-image '
    'table-layout caption-side empty-cells cursor caret-color orphans widows tab-size tab-interval tab-stops quotes float '
    'clear min-width min-height page size page-break-before page-break-after page-break-inside break-before break-after '
    'break-inside punctuation-wrap layout-grid-mode layout-grid behavior panose-1 zoom-in user-select background-repeat '
    'background-position background-size background-attachment background-clip background-origin interpolation-mode '
    '-ms-interpolation-mode -webkit-text-size-adjust -ms-text-size-adjust -moz-text-size-adjust -webkit-nbsp-mode '
    '-webkit-line-break -webkit-text-stroke-width -webkit-text-decorations-in-effect -webkit-tap-highlight-color '
    '-webkit-font-smoothing -moz-osx-font-smoothing -webkit-border-horizontal-spacing -webkit-border-vertical-spacing '
    '-webkit-hyphens -ms-hyphens -moz-hyphens -inter-ideograph -aqua-darkmode'.split())
_HARMLESS_AT = frozenset({'font-face', 'page', 'charset', 'list', 'namespace'})
_UNKNOWN = '?'  # stands among the declarations for something that is not understood


def _number(value):
    """(number, unit), or (None, '') for anything else."""
    found = _NUMBER.fullmatch(value) if len(value) <= 40 else None
    return (float(found[1]), found[2] or '') if found else (None, '')


def _colour(value):
    """'#rrggbb', 'transparent', or '' for a colour that cannot be told."""
    value = _NAMED.get(value, value)
    if value == 'transparent':
        return value
    if re.fullmatch('#[0-9a-f]{3}', value):
        return '#' + ''.join(2 * digit for digit in value[1:])
    if re.fullmatch('#[0-9a-f]{6}', value):
        return value
    found = _RGB.fullmatch(value)
    if not found:
        return ''
    if found[4] is not None:
        alpha = float(found[4]) / (100 if found[5] else 1)
        if alpha == 0:
            return 'transparent'
        if alpha < 0.9:
            return ''
    return '#' + ''.join(f'{min(int(part), 255):02x}' for part in found.group(1, 2, 3))


def _attribute_colour(value):
    value = value.strip().lower()[:MAX_VALUE]
    return f'#{value}' if re.fullmatch('[0-9a-f]{6}', value) else value


def _alike(one, two):
    """Two '#rrggbb' that a reader can hardly tell apart."""
    return sum(abs(int(one[at:at + 2], 16) - int(two[at:at + 2], 16)) for at in (1, 3, 5)) < 90


def _plain(css):
    """CSS without its comments and with every string emptied; and whether a string held something that could
    be read as CSS. In one pass, because a quote can stand in a comment and the other way round."""
    kept, at, odd = [], 0, False
    for found in re.finditer(r"""/\*|["']""", css):
        if found.start() < at:
            continue
        kept.append(css[at:found.start()])
        if found[0] == '/*':
            end = css.find('*/', found.end())
            if end == -1:
                return ''.join(kept), odd
            at = end + 2
            continue
        line = css.find('\n', found.end())
        line = len(css) if line == -1 else line
        end = css.find(found[0], found.end(), line)
        text = css[found.end():line if end == -1 else end]
        odd = odd or end == -1 or text.endswith('\\') or any(mark in text for mark in ('{', '}', ';', '/*'))
        kept.append('""')
        at = line if end == -1 else end + 1
    kept.append(css[at:])
    return ''.join(kept), odd


def _unescape(css):
    return re.sub(r'\\([0-9a-f]{1,6})\s?', lambda m: chr(int(m[1], 16)) if int(m[1], 16) < 0x110000 else '', css,
                  flags=re.IGNORECASE | re.ASCII)


def _declarations(css):
    """{property: (value, important)}, lower-case, of CSS that ``_plain`` has cleaned. The last one wins, unless an
    earlier one is !important. Harmless ones are left out; what is not understood is there as ``_UNKNOWN``."""
    found = {}
    for part in css.split(';'):
        name, colon, value = part.partition(':')
        name = name.strip()
        if not name and not value.strip():
            continue
        if len(name) <= 60 and '\\' in name:
            name = _unescape(name)
        if not colon or len(name) > 60 or not name.isascii():
            found[_UNKNOWN] = ('', True)
            continue
        name = name.lower()
        if name in _HARMLESS or name.startswith('mso-') and name != 'mso-hide':
            continue
        value = value.strip()
        readable = len(value) <= MAX_VALUE and '\\' not in value and value.isascii()
        value = ' '.join(_unescape(value[:MAX_VALUE]).lower().split())
        strong = value.endswith(('!important', '! important'))
        if strong:
            value = value.rpartition('!')[0].strip()
        if name not in _USED or not readable:
            found[_UNKNOWN] = ('', True)
        if name in _USED and (strong or not found.get(name, ('', False))[1]):
            found[name] = (value, strong)
    return found


def _together(layers):
    """The declarations of several rules, the weakest first, as {property: value}."""
    found = {}
    for layer in layers:
        for name, (value, strong) in layer.items():
            if strong or name not in found or not found[name][1]:
                found[name] = (value, strong)
    return {name: value for name, (value, _) in found.items()}


class _Rules:
    """The rules of the mail's <style> blocks whose selector is one part, such as ``p``, ``.name`` or ``p.name#id``."""

    def __init__(self, styles):
        self.by_key = {}      # 'p' | '.name' | '#id' | '*' -> [(weight, order, tag, needed names, declarations)]
        self.unsure = False   # a rule was left out that could hide text
        self.count = 0
        self.known = {}
        for css in styles:
            self._read(css.replace('<!--', '').replace('-->', ''))

    def _read(self, css):
        css, odd = _plain(css)
        if odd or any(name.lower() not in _HARMLESS_AT for name in re.findall(r'@([-\w\\]{0,30})', css)):
            self.unsure = True
        depth, start, selector = 0, 0, ''
        for brace in re.finditer(r'[{}]', css):
            if brace[0] == '{':
                depth += 1
                if depth == 1:
                    selector, start = css[start:brace.start()].rpartition(';')[2].strip(), brace.end()
            elif depth:
                depth -= 1
                if depth:
                    continue
                if self.count >= MAX_RULES:
                    self.unsure = True
                    return
                if not selector.startswith('@'):
                    self._add(selector, _declarations(css[start:brace.start()]))
                start = brace.end()
            else:  # a stray closing brace
                self.unsure = True
                start = brace.end()
        self.unsure = self.unsure or depth > 0

    def _add(self, selector, declared):
        self.count += 1
        if not declared:
            return
        for one in selector.split(',', MAX_RULES - self.count + 1):
            self.count += 1
            one = one.strip()
            found = _SELECTOR.fullmatch(one) if len(one) <= MAX_VALUE else None
            if not found or not one:
                if not _STATE.search(one[-20:]):
                    self.unsure = True
                continue
            tag = '' if found[1] in (None, '*') else found[1].lower()
            names = re.findall(r'[.#][-\w]+', found[2])
            weight = (sum(name[0] == '#' for name in names), len(names), bool(tag))
            self.by_key.setdefault(names[0] if names else tag or '*', []).append(
                (weight, self.count, tag, frozenset(names), declared))

    def of(self, tag, names):
        """What the rules say about an element with these '.class' and '#id' names, the strongest last."""
        known = (tag, names)
        if known not in self.known:
            rules = [rule for key in ('*', tag, *names) for rule in self.by_key.get(key, ())
                     if rule[2] in ('', tag) and rule[3] <= names]
            self.known[known] = [rule[4] for rule in sorted(rules, key=lambda rule: rule[:2])]
        return self.known[known]


@dataclass(frozen=True)
class _Look:
    """How text looks at one place, inherited from the element around it."""
    gone: bool = False       # nothing inside can bring it back
    odd: bool = False        # something around it is not understood
    invisible: bool = False
    tiny: bool = False
    size: float = 16         # in pixels; None when it cannot be told
    colour: str = '#000000'  # '' when it cannot be told
    background: str = '#ffffff'  # '' when it cannot be told, for example a picture

    @property
    def hidden(self):
        return self.gone or self.invisible or self.tiny or self.colour == 'transparent'

    @property
    def blends_in(self):
        return bool(self.colour) and self.colour == self.background

    @property
    def unsure(self):
        return (self.odd or self.size is None or self.size < 5 or not self.colour or not self.background
                or self.colour != 'transparent' and _alike(self.colour, self.background))


def _place(value):
    """'gone', 'odd' or '' for a distance that can move text off the page."""
    if value in _AS_IT_IS:
        return ''
    number, unit = _number(value)
    if number is None:
        return 'odd'
    if number <= (-50 if unit in ('em', 'rem') else -500):
        return 'gone'
    pixels = number * _PIXELS.get(unit, 10)
    return '' if -45 <= pixels <= 700 or unit == '%' and 0 <= number <= 100 else 'odd'


def _hides(name, css):
    """'gone', 'odd' or '' for everything but size, colour and visibility."""
    told = {'odd'} if _UNKNOWN in css else set()
    display = css.get('display', '')
    if display not in _SHOWN_AS:
        told.add('gone' if display == 'none' else 'odd')
    if css.get('opacity', '') not in _AS_IT_IS:
        number, unit = _number(css['opacity'])
        if number == 0:
            told.add('gone')
        elif number is None or number / (100 if unit == '%' else 1) < 0.5:
            told.add('odd')
    clips = [css.get(one, '') for one in _CLIPS]
    if any('hidden' in clip or 'clip' in clip for clip in clips):
        for one in _SIZES:
            if css.get(one, '') in _AS_IT_IS:
                continue
            number, unit = _number(css[one])
            if number == 0:
                told.add('odd' if name in _TABLE else 'gone')  # a cell grows with its text
            elif number is None or number < 12:
                told.add('odd')
    told.update(_place(css.get(one, '')) for one in _PLACES)
    told.update('odd' if _place(one) else '' for one in css.get('margin', '').split()[:5])
    if css.get('position', '') not in _AS_IT_IS | {'relative'} or css.get('z-index', '').startswith('-'):
        told.add('odd')
    clip, path, transform = (css.get(one, '') for one in ('clip', 'clip-path', 'transform'))
    if (clip.replace(' ', '').startswith(('rect(0', 'rect(1px,1px')) or re.match(r'inset\((?:50|100)%', path)
            or re.search(r'scale\(0(?:\.0{0,20})?[,)]', transform)):
        told.add('gone')
    elif not {clip, path, transform} <= _AS_IT_IS:
        told.add('odd')
    for one, least, most in (('line-height', 0.7, 200), ('letter-spacing', -0.2, 1), ('word-spacing', -0.3, 2)):
        if css.get(one, '') in _AS_IT_IS:
            continue
        number, unit = _number(css[one])
        if number is None:
            told.add('odd')
        else:  # as a share of a letter's height
            share = number / 100 if unit == '%' else number if unit in ('', 'em') else number * _PIXELS.get(unit, 0) / 13
            if not least <= share <= most:
                told.add('odd')
    return 'gone' if 'gone' in told else 'odd' if 'odd' in told else ''


def _sized(value, around):
    """(tiny, size in pixels) of a font size."""
    if value in ('', 'inherit', 'unset'):
        return around.tiny, around.size
    if value in ('smaller', 'larger'):
        return around.tiny, around.size and around.size * (0.83 if value == 'smaller' else 1.2)
    if value in _KEYWORD_SIZES:
        return False, _KEYWORD_SIZES[value]
    number, unit = _number(value)
    if number is None or unit not in ('', 'px', 'pt', 'em', '%', 'rem'):
        return number == 0, None
    if unit in ('em', '%'):
        share = number / (100 if unit == '%' else 1)
        return around.tiny or number == 0, around.size and around.size * share
    return number <= 2 if unit in ('px', 'pt') else number == 0, number * _PIXELS[unit]


def _look(around, name, css, attributes):
    css = dict(css)
    told, size = _hides(name, css), css.get('font-size')
    if 'font' in css and css['font'] not in _AS_IT_IS:
        found = _FONT.search(css['font'] + ' ')
        if found and found[2] and _hides(name, {'line-height': found[2].rstrip(',')}):
            told = told or 'odd'
        if size is None:
            known = [word for word in css['font'].split() if word in _KEYWORD_SIZES]
            size = found[1] if found else known[0] if known else '?'
    tiny, pixels = _sized(size or '', around)
    invisible = around.invisible
    visibility = css.get('visibility', '')
    if visibility in ('hidden', 'collapse'):
        invisible = True
    elif visibility in ('visible', 'initial'):
        invisible = False
    elif visibility not in _AS_IT_IS:
        told = told or 'odd'
    colour = css.get('color') or _attribute_colour(attributes.get('color', '') or name == 'body' and attributes.get('text') or '')
    background = around.background
    given = css.get('background-color') or css.get('background') or _attribute_colour(attributes.get('bgcolor', ''))
    if css.get('background-image', 'none') not in _AS_IT_IS or 'background' in attributes:
        background = ''
    elif given and given not in _AS_IT_IS:
        given = _colour(given)
        background = around.background if given == 'transparent' else given
    odd_tag = name in _ODD or len(attributes.get('class', '').split()) > MAX_CLASSES
    return replace(
        around, gone=around.gone or name == 'template' or 'hidden' in attributes or told == 'gone',
        odd=around.odd or told == 'odd' or odd_tag, invisible=invisible, tiny=tiny, size=pixels,
        colour=around.colour if colour in _AS_IT_IS or colour == 'currentcolor' else _colour(colour), background=background)


def attributes_of(name, tag):
    """{attribute: value} of an opening tag; the first of two with one name counts."""
    attributes = {}
    for found in _ATTRIBUTE.finditer(tag[:MAX_TAG], len(name)):
        attributes.setdefault(found[1].lower(), html.unescape(found[2] or found[3] or found[4] or ''))
    return attributes


class Hidden:
    """Follows the open elements. ``now`` says whether text at this place is hidden, ``unsure`` that it cannot be told."""

    def __init__(self, styles):
        self.rules = _Rules(styles)
        self.open = []    # (tag, how text looks inside it)
        self.count = {}
        self.too_deep = False
        self.mixed_up = False  # tags are nested so that a browser may still hide what follows

    @property
    def look(self):
        return self.open[-1][1] if self.open else _Look()

    @property
    def now(self):
        look = self.look    # a rule that was left out may give the text another background: kept, but unsure
        return look.hidden or look.blends_in and not self.rules.unsure

    @property
    def unsure(self):
        return self.rules.unsure or self.mixed_up or self.look.unsure

    def _pop(self, asked=True):
        name, look = self.open.pop()
        self.count[name] -= 1
        if not asked and name in _REOPENED and (look.hidden or look.unsure):
            self.mixed_up = True

    def start(self, name, attributes, cut=False):
        """An opening tag. ``cut``: it was too long to be read to its end."""
        if name in _VOID:
            return
        if self.open and (name in _CLOSED_BY_ITS_LIKE and self.open[-1][0] == name
                          or name in _ENDS_A_PARAGRAPH and self.open[-1][0] == 'p'):
            # an old-style page leaves the paragraph open around a table
            self.mixed_up = self.mixed_up or name == 'table' and self.now
            self._pop()
        if len(self.open) >= MAX_DEPTH:
            self.too_deep = True
            return
        names = [f'.{one}' for one in attributes.get('class', '').split()[:MAX_CLASSES]]
        if attributes.get('id', '').strip():
            names.append(f"#{attributes['id'].strip()}")
        css, odd = _plain(attributes.get('style', ''))
        own = _declarations(css)
        if odd or cut:
            own[_UNKNOWN] = ('', True)
        layers = self.rules.of(name, frozenset(names))
        self.open.append((name, _look(self.look, name, _together([*layers, own]), attributes)))
        self.count[name] = self.count.get(name, 0) + 1

    def end(self, name):
        """A closing tag. A stray one, a </b> inside a <div> or a </div> inside a table cell ends nothing."""
        if not self.count.get(name):
            return
        for tag, _ in reversed(self.open):
            if tag == name:
                break
            if name in _FORMATTING and tag not in _FORMATTING or tag in _WALL and name not in _TABLE:
                return
        while self.open[-1][0] != name:
            self._pop(asked=False)
        self._pop()
