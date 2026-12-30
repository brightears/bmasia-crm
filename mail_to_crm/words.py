"""What the words of a mail are about: cancelling, invoices, prices, the contract, removing records.

These lists only add cases and clicks. They allow nothing, and they can never be complete: that is why
MAIL_TO_CRM_ALL_CHANGES_WAIT exists. Where a wording is uncertain it counts, because a case too many costs a
look and a missed cancellation costs a customer. What is taken out first is only what is known to be harmless:
"cancel the meeting", "confirm receipt", "free of charge", and the disclaimer below a mail.
"""
from __future__ import annotations

import re
import unicodedata

_UNITS = r'(?:zones?|months?|years?|quarters?|annum|locations?|outlets?|propert(?:y|ies)|venues?|players?|hotels?|branch|stores?|sites?' \
         r'|zonen?|monat|jahr|quartal|standort|filiale)'
_CURRENCY = r'(?:THB|USD|SGD|EUR|HKD|GBP|AUD|MYR|IDR|VND|PHP|baht|dollars?|euros?|บาท|US\$|S\$|HK\$|[$€£฿¥])'
_MONTH = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|jän|mär|mai|okt|dez)\w{0,7}'
# "from May", "at the end of the month", "ab Mai": a day on which something ends, so not a song and not tonight
_WHEN = rf'(?:from|as of|by|after|until|starting|beginning|effective|end of|ab|zum|ende|bis)\s(?:(?:the|next|this|of|end|dem|den|\d{{1,2}}\.?)\s){{0,3}}(?:{_MONTH}|month|year|\d{{4}}|monats?|jahres?)\b'
_NOUN = r'(?:services?|subscriptions?|contracts?|accounts?|agreements?|licen[cs]es?|cooperation|collaboration|partnership|plans?)'
_THEIRS = r'(?:using |with )?(?:(?:the|our|your|this|that|all|my|both|every|any)\s){0,2}(?:(?!of\b|at\b|in\b|for\b)[\w-]+\s){0,2}'

_ANOTHER_ONE = r'zu eine[mr] (?:anderen|neuen) (?:anbieter|dienstleister|firma|unternehmen)'

_CANCEL = re.compile(
    r"\bcancel\w*|\bterminat(?:e|es|ed|ing|ion)\b|\bdiscontinu\w*|\bnon-?renewal|\bunsubscrib\w*|\bdeactivat\w*"
    r"|\b(?:not|n[o']t|don.t|won.t|no longer)\b[^.\n]{0,30}\b(?:renew\w*|continue|extend|proceed|go ahead|need (?:the|your) (?:service|music))"
    r"|\bno longer (?:need|require|want|use|wish)\b|\bgiv(?:e|es|ing)\b[^.\n]{0,25}\bnotice\b|\b(?:gave|given|serv(?:e|ing)) (?:\w+ ){0,2}notice\b"
    rf"|\b(?:stop\w*|end(?:s|ed|ing)?|clos\w*|quit\w*|suspend\w*|paus\w*|freez\w*|leav\w*(?! the account))\s{_THEIRS}{_NOUN}\b"
    rf"|\b(?:stop|end|quit|suspend|pause)(?:p?ing)?\b[^.\n]{{0,40}}\b{_WHEN}|\bclos(?:e|ing)\b[^.\n]{{0,30}}\b(?:for good|permanently)\b"
    r"|\b(?:put|place|putting)\b[^.\n]{0,30}\bon hold\b|\bopt out of (?:the|our|your|this) (?:contract|agreement|service|subscription)"
    r"|\b(?:switch|mov|chang)\w* (?:over )?to (?:another|an?other|a different|a new) (?:provider|supplier|vendor|service)"
    # fewer zones
    r"|\b(?:reduc|downgrad|downsiz)\w*\b(?:(?!volume|noise|sound|bass|loud)[^.\n]){0,30}\b(?:zones?|locations?|outlets?|venues?|plan|package|subscription)\b"
    r"|\bremov(?:e|ing) (?:(?:the|our|one|two|three|four|five|some|\d{1,2}|pool|lobby|bar)\s){0,3}zones?\b"
    r"|\btak(?:e|ing|en)\b[^.\n]{0,30}\boff (?:our|the|your|this) (?:plan|contract|subscription|services?(?! (?:area|counter|entrance|menu)))\b"
    # "we would like to leave", but not "leave a review" or "leave the music on"
    rf"|\bwe(?:'d like| would like| want| wish| decided| have decided|'ve decided) to leave(?=\s*(?:$|[,;:)]|{_WHEN}|at the {_WHEN}))"
    # somebody else, the last month, no more bills
    r"|\b(?:go|going|went|gone) with (?:somebody|someone) else\b(?! (?:as|to|at|in|on)\b)"
    r"|\b(?:go|going|went|gone) with (?:another|a different|an alternative) (?:provider|supplier|company|vendor|partner)\b"
    r"|\b(?:is|be|was) (?:our|my) (?:very )?last month\b(?!')|\blast month with you\b"
    r"|\bno (?:more|further) (?:billing|bills?|invoic(?:es?|ing)|charges?)\b(?! (?:is|are|was|were|open|due|pending|outstanding|left|missing)\b)"
    r"|\bstop (?:billing|invoicing)\b|\bstop charging (?:us|our|my)\b"
    r"|(?:\bnot|\bnever|n't) (?:bill|charge|invoice) us (?:any ?more|again|further|from)\b"
    # German
    r'|(?<!\ban)(?<!\bange)(?<!\bver)(?<!\bverge)(?<!\banzu)kündig\w*|\babbestell\w*|\babzubestellen|\bstornier\w*|\bbeend(?:en|et|igen|igt)\b|\bvertragsende\b'
    r'|\bnicht (?:mehr |weiter )?(?:verlänger\w*|weiterführen|fortsetzen|fortführen)|\bausst(?:eigen|ieg)\b|\bpausier\w*'
    r'|\bhör(?:en|e|t)\b[^.\n]{0,40}\bauf(?=\s*(?:$|[,;:)]))|\b(?:brauch|benötig|nutz)\w*\b[^.\n]{0,30}\bnicht (?:mehr|weiter)\b'
    rf'|\b{_WHEN}[^.\n]{{0,20}}\b(?:abstellen|einstellen|abschalten|stoppen)\b|\bschließ\w*[^.\n]{{0,20}}\b(?:konto|account)\b'
    r'|\b(?:reduzier|verringer)\w*[^.\n]{0,30}\b(?:zonen?|standorte?n?)\b|\b(?:zonen?|standorte?n?)\b[^.\n]{0,30}\b(?:reduzier|verringer)\w*'
    r'|\brésili\w*|\brescind\w*'
    r'|\banbieterwechsel\w*|\b(?:anbietern?|dienstleistern?)\b[^.\n]{0,20}\b(?:ge|zu)?wechsel\w*'
    r'|\bwechsel\w*[^.\n]{0,30}\b(?:anbietern?|dienstleistern?)\b'
    rf'|\bgehen\b[^.\n]{{0,30}}\b{_ANOTHER_ONE}\b|\b{_ANOTHER_ONE} (?:gehen|gegangen|(?:ge)?wechsel\w*)\b'
    r'|\bnicht (?:mehr |länger )?weiter(?:zu)?machen\b|\b(?:wir machen|machen wir)\b[^.\n]{0,30}\bnicht (?:mehr |länger )?weiter\b'
    r'|\bwiderruf(?!s(?:recht|belehrung|frist|formular))\w*|\bwiderrief\w*'
    # Thai
    r'|ขอเลิก(?!งาน|เรียน|ประชุม)|(?<!เพลงนี้)(?<!เพลงนั้น)(?<!เพลง)ไม่เอาแล้ว|เปลี่ยนไปใช้(?:ของ)?(?:เจ้า|บริษัท|ผู้ให้บริการ)อื่น'
    r'|ยกเลิก|บอกเลิก|เลิกใช้|เลิกสัญญา|ไม่ต่อ(?:สัญญา|อายุ|แล้ว|บริการ)|หยุด(?:การ)?(?:ใช้|บริการ)|ไม่ใช้บริการ|ไม่(?:ต้องการ|ประสงค์)(?:จะ|ที่จะ)?(?:ใช้|ต่อ)'
    r'|ยุติ|(?:พัก|ระงับ)(?:การใช้)?บริการ|ปิดกิจการ|ลด(?:จำนวน)?โซน', re.IGNORECASE)
_INVOICE = re.compile(r'\b(?:invoic\w*|payments?|paid|unpaid|refund\w*|credit notes?|receipts?|overdue(?! thanks)|purchase orders?|withholding tax|vat)\b'
                      r'|\brechnung(?:en|s(?!wesen)\w*)?\b|\bzahlung\w*|\bbezahl\w*|\bgutschrift\w*|\büberweis\w*'
                      r'|ใบแจ้งหนี้|ชำระ|ใบเสร็จ|ใบกำกับภาษี|หัก ณ ที่จ่าย|โอนเงิน', re.IGNORECASE)
_MONEY = re.compile(rf'{_CURRENCY}\s?\d|\d[\d,.]{{0,15}}(?:-\s?)?\s?(?:k|m)?\s?{_CURRENCY}|(?-i:\b(?:Bt|Rp|RM)\.?\s?\d)'
                    rf'|(?:thousand|hundred|tausend|hundert)\s?{_CURRENCY}|(?:ร้อย|พัน|หมื่น|แสน)บาท|\d\s?ต่อ(?:โซน|เดือน|ปี)'
                    rf'|(?:\d[\d,.]{{2,12}}(?:-|\s?k)?|\d{{1,4}}\s?k|thousand|hundred|tausend|hundert)\s?(?:/|(?:per|an?|each|every|pro|je|im|for each)\s){_UNITS}\b',
                    re.IGNORECASE)
_PRICE = re.compile(r'\b(?:pric(?:e|es|ed|ing)|discount\w*|fees?|costs?|budget(?! (?:hotels?|rooms?|brands?|airlines?|chains?))|quot(?:e|es|ation|ations))\b|ราคา|ส่วนลด|แพง'
                    r'|\b(?:your|our|the|a|new|monthly|annual|yearly|special|lower|better|renewal|agreed|flat) (?:best |new |monthly |annual )?rates?\b(?! (?:does|do|is the|of)\b)'
                    r'|\b(?:your|an|new|better|best|special) (?:best |new )?offer\b|\btoo expensive\b|\bcheaper\b'
                    r'|\d\s?(?:%|percent|per cent|prozent)\s?(?:off|less|lower|rabatt|nachlass|günstiger)'
                    r'|\b\w{0,20}preis(?:e|en|es)?\b|\b(?:rabatt\w*|nachlass|kosten|gebühr\w*|angebot\w*|kostenvoranschl\w*)\b|\bzu teuer\b', re.IGNORECASE)
_CONTRACT = re.compile(r'\b(?:contracts?|contractual\w*|agreements?|renew\w*|notice period|(?:payment|contract|new|your|our) terms(?! of address)'
                       r'|terms of (?:the |our |your )?(?:contract|agreement|service|payment|renewal))\b'
                       r'|vertr(?:ag|äge)\w*|\bverlänger\w*|\blaufzeit\w*|สัญญา|ต่ออายุ', re.IGNORECASE)
_RECORD = r'(?:data|records?|contacts?|accounts?|compan(?:y|ies)|profiles?|details|information|entr(?:y|ies)|everything|daten|kontakte?|konto|konten|eintr(?:ag|äge))'
_RECORDS = re.compile(rf'\b(?:merg|delet|eras)\w*|\blösch\w*[^.\n]{{0,40}}\b{_RECORD}\b|\b{_RECORD}\b[^.\n]{{0,40}}\b(?:ge)?lösch(?:en|t)\b'
                      r'|\bduplicate (?:record|contact|company|account)s?\b|ลบข้อมูล', re.IGNORECASE)

# ------------------------------------------------------------------ what is known to be harmless

_THING = (r'(?:meetings?|appointments?|visits?|trainings?|events?|part(?:y|ies)|function|wedding|demo|webinar|updates?|songs?|tracks?|playlists?'
          r'|calls?(?! (?:me|us|him|her|them|back|the|\+?\d))|noise)')
_LIED = r'(?:lied(?:er)?|song|titel|playlist|\w{0,20}musik|veranstaltung|feier|party|termin|besprechung)'
# The thing itself is cancelled or ended, not the service: only when the sentence names no service either.
_OTHER_END = re.compile(
    rf"\bnoise[- ]cancel\w*|\bcancel(?:l?ed|l?ing|s)? (?:(?:the|my|our|your|this|that|an?|today's|tomorrow's|next|friday|monday|staff) ){{1,2}}{_THING}\b|\bcancel(?:l?ing)? (?:out )?(?:the )?noise\b"
    rf"|\b{_THING} (?:(?:on|for|this|next|\w+day) ){{0,3}}(?:is|are|was|were|has been|have been|got) cancell?ed\b"
    r"|\bunsubscrib\w* [^.\n]{0,40}\b(?:newsletters?|mailing list|e-?mails?)\b"
    rf"|\b{_LIED}\b[^.\n]{{0,20}}\bbeend(?:en|et)\b|ยกเลิก(?:เพลงนี้|เพลงนั้น|นัด|การประชุม|ประชุม)", re.IGNORECASE)
_SERVICE = re.compile(rf'\b(?:{_NOUN}|zones?|renew\w*|abos?|abonnements?|dienst\w*|konto)\b|vertr(?:ag|äge)|\b(?:and|or|plus|also|und|sowie)\b[^.\n]{{0,30}}\bmus[ik]|บริการ|สัญญา',
                      re.IGNORECASE)
_HARMLESS = re.compile(
    r"\bfree of (?:cost|charge)\b|\bat all costs?\b|\bcosts? (?:\w+ )?(?:nerves|time|energy)\b|\bkosten sie (?:den|die|das|unser\w*|mal)\b"
    r"|\bpric(?:e|es) of (?:coffee|food|tea|beer|wine|drinks?|rooms?)\b"
    r"|\b(?:paid|pay|paying) (?:(?:an?|us|you|them|more|no|our|your|close|special|short|quick) ){0,3}(?:visit|attention|compliments?|respects?)\b"
    r"|\b(?:confirm\w*|acknowledg\w*) (?:the |your )?receipt(?: of (?:your|this|the|my) (?:e-?mail|mail|message|letter))?\b(?! (?:of|for)\b)"
    r"|\breceipt of (?:your|this|the|my) (?:e-?mail|mail|message|letter)\b"
    r"|\brenew\w* (?:the|our|your|this|my) (?:\w+ )?(?:playlists?|songs?|passwords?|certificates?)\b"
    # a song or this mail is deleted, and nothing that we store is named after it
    rf"|\b(?:merg|delet|eras)\w*[^.\n]{{0,30}}\b(?:songs?|tracks?|playlists?|button|key)\b(?![^.\n]{{0,80}}\b{_RECORD}\b)"
    r"|\bdelet(?:e|ing) (?:this|the) (?:e-?mail|message)\b(?: and (?:any|all) \w+)?"
    r"|\b(?:einwilligung|zustimmung)\b[^.\n]{0,60}\bwiderruf\w*|\bwiderruf\w*[^.\n]{0,30}\b(?:einwilligung|zustimmung)\b"
    r"|\b(?:vat|tax)(?: ?(?:id|no|number|reg\w*))?[ .:#]{0,4}\d[\d -]{6,20}", re.IGNORECASE)
# The standard text below a mail, from its first words to the end of its sentence.
_DISCLAIMER = re.compile(
    r"\b(?:if you (?:are not|have received|received)|this (?:e-?mail|message|communication)|the (?:information|contents?)|any (?:unauthori[sz]ed|use))\b[^.!?\n]{0,300}"
    r"\b(?:intended (?:recipient|solely|only)|in error|by mistake|confidential|privileged|unauthori[sz]ed|not constitute|binding)\b[^.!?\n]{0,300}"
    r"|\b(?:wenn|falls|sollten) sie nicht\b[^.!?\n]{0,120}\b(?:adressat|empfänger)\b[^.!?\n]{0,300}"
    r"|\b(?:diese (?:e-?mail|nachricht)|der inhalt dieser (?:e-?mail|nachricht))\b[^.!?\n]{0,200}\bvertraulich\w*[^.!?\n]{0,200}", re.IGNORECASE)
_GREETING = re.compile(r'^\W*(?:(?:best|kind|warm|many)?\s?(?:regards|wishes)|sincerely|yours \w+|mit freundlichen grüßen|(?:viele|beste|liebe|freundliche) grüße'
                       r'|ขอแสดงความนับถือ|ด้วยความเคารพ)\b.{0,20}$', re.IGNORECASE)
_WEB = re.compile(r'https?://|\bwww\.|\S@\S', re.IGNORECASE)


def above_greeting(text) -> str:
    """What stands before "Best regards", so without the signature."""
    kept = []
    for line in str(text or '').splitlines():
        if _GREETING.match(line.strip()):
            break
        kept.append(line)
    return '\n'.join(kept).strip()


def _joined(text) -> str:
    """One line per paragraph, so that a wrapped line hides nothing, and one way to write each letter."""
    text = unicodedata.normalize('NFC', str(text or '')).replace('’', "'").replace('‘', "'")
    kept, signature = [], False
    for line in text.splitlines():
        line = ' '.join(line.split())
        # Below the greeting a line with a web or mail address is advertising, unless it says something after all.
        if signature and len(line) <= 80 and _WEB.search(line) and not _CANCEL.search(line) and not _MONEY.search(line):
            continue
        signature = signature or bool(_GREETING.match(line))
        kept.append(line)
    text = '\n'.join(' '.join(part.split('\n')) for part in re.split(r'\n{2,}', '\n'.join(kept)))
    return re.sub(r'(?<=\d)\.(?= \w)', '', text)  # "31. März" does not end a sentence


def _said(text) -> str:
    """The text without the standard disclaimers and the harmless wordings."""
    text = _DISCLAIMER.sub(lambda found: found[0] if _CANCEL.search(found[0]) or _MONEY.search(found[0]) else ' ', _joined(text))
    return _HARMLESS.sub(' ', text)


def _cancels(said) -> bool:
    return any(_CANCEL.search(one if _SERVICE.search(one) else _OTHER_END.sub(' ', one)) for one in re.split(r'[.!?\n]+', said))


def says_cancel(text) -> bool:
    """Whether it speaks of cancelling, stopping, pausing or having less. A cancelled meeting is none."""
    return _cancels(_said(text))


def about_invoices(text) -> bool:
    return bool(_INVOICE.search(_said(text)))


def about_records(text) -> bool:
    """Whether it speaks of deleting or merging what we store, not of a song."""
    return bool(_RECORDS.search(_said(text)))


def case_topic_for(text) -> str:
    """The topic under which this has to go to somebody, or '' when it may be passed on as a change."""
    said = _said(text)
    for topic, found in (('renewal', _cancels(said)), ('finance', _INVOICE.search(said)), ('sales', _MONEY.search(said) or _PRICE.search(said)),
                         ('renewal', _CONTRACT.search(said)), ('unclear', _RECORDS.search(said))):
        if found:
            return topic
    return ''
