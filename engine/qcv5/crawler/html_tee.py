"""One HTML tokenization feeding several HTMLParser subclasses (PERF-1D).

QC parses each page with three HTMLParser subclasses: the V5 link Parser, the V6 layout skeleton (qc6.domain.templates)
and the V6 SEO elements (qc6.seo_extract). Each used to tokenize the whole page again; tokenizing is about 19 ms of a
150 KB page. TeeParser tokenizes once and hands every event, in order, to each of them, so each one sees exactly the
calls it would have made itself:

* the same tokenizer (html.parser.HTMLParser with convert_charrefs=True, the default all three use), the same input
  and the same feed / close split: events produced by feed() go to every parser, events produced only by close()
  go only to the parsers that used to call close() themselves ("closers");
* getpos() inside a handler: the line and offset are copied to the parser before each call;
* an exception inside one parser's handler stops that parser only, as it would have stopped its own feed(); it is
  kept in `errors` for the caller to treat as before (V5 and the skeleton ignored such errors; seo_extract reported
  them). An exception in the tokenizer itself stops every parser, as it would have stopped each of them.

The callers use it only for input that every parser used to read whole (no per-parser length cut applies)."""
from __future__ import annotations

from html.parser import HTMLParser
from typing import Dict, Iterable, List, Sequence

EVENTS = ("handle_starttag", "handle_startendtag", "handle_endtag", "handle_data", "handle_comment", "handle_decl",
          "handle_pi", "unknown_decl", "handle_charref", "handle_entityref")


class TeeParser(HTMLParser):
    def __init__(self, parsers: Sequence[HTMLParser]):
        super().__init__(convert_charrefs=True)
        for p in parsers:
            if not getattr(p, "convert_charrefs", True):
                raise ValueError("TeeParser needs parsers that tokenize with convert_charrefs=True")
        self.parsers: List[HTMLParser] = list(parsers)
        self.errors: Dict[int, BaseException] = {}          # id(parser) -> what stopped it
        self._set_targets(list(self.parsers))

    def _set_targets(self, targets: List[HTMLParser]) -> None:
        self._targets = targets
        # each parser's handler methods, bound once (a page has tens of thousands of events)
        self._bound = {name: tuple((p, getattr(p, name)) for p in targets) for name in EVENTS}

    def _stop(self, p: HTMLParser, exc: BaseException) -> None:
        self.errors.setdefault(id(p), exc)
        if getattr(p, "tee_error", None) is None:
            p.tee_error = exc                                # the caller reads it from the parser it handed in
        self._set_targets([x for x in self._targets if x is not p])

    def _emit(self, name: str, *args) -> None:
        ln, off = self.lineno, self.offset
        for p, fn in self._bound[name]:
            p.lineno, p.offset = ln, off
            try:
                fn(*args)
            except Exception as e:                           # noqa: BLE001 - that parser stops, the others carry on
                self._stop(p, e)

    def handle_starttag(self, tag, attrs):
        self._emit("handle_starttag", tag, attrs)

    def handle_startendtag(self, tag, attrs):
        self._emit("handle_startendtag", tag, attrs)

    def handle_endtag(self, tag):
        self._emit("handle_endtag", tag)

    def handle_data(self, data):
        self._emit("handle_data", data)

    def handle_comment(self, data):
        self._emit("handle_comment", data)

    def handle_decl(self, decl):
        self._emit("handle_decl", decl)

    def handle_pi(self, data):
        self._emit("handle_pi", data)

    def unknown_decl(self, data):
        self._emit("unknown_decl", data)

    def handle_charref(self, name):
        self._emit("handle_charref", name)

    def handle_entityref(self, name):
        self._emit("handle_entityref", name)

    def run(self, html: str, closers: Iterable[HTMLParser] = ()) -> "TeeParser":
        """feed(html) to every parser, then close() for the closers only. A closer's own close() (its post-processing)
        is still the caller's to call, as before; its tokenizer has nothing left to read by then."""
        try:
            self.feed(html)
        except Exception as e:                               # noqa: BLE001 - the tokenizer itself failed
            for p in tuple(self._targets):
                self._stop(p, e)
            return self
        self._set_targets([p for p in closers if any(p is t for t in self._targets)])
        try:
            self.close()
        except Exception as e:                               # noqa: BLE001
            for p in tuple(self._targets):
                self._stop(p, e)
        return self

    def error_of(self, p: HTMLParser):
        return self.errors.get(id(p))
