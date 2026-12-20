"""Convert public-safe CSV or TSV text to a Markdown table. No network or file inputs."""
from __future__ import annotations

import argparse
import csv
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import re
import unicodedata


SKILL = "table-markdown"
MAX_BYTES = 16_384
MAX_ROWS = 200
MAX_COLUMNS = 16
MAX_CELL = 512
MAX_REQUEST = 128 * 1024
# Treat text as literal table cells. Do not pass through raw HTML, embedded
# links, images or formatting. Only the line break below is generated markup.
MARKUP = re.compile(r"([\\|*_\x60~\[\]$])")


def _cell(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip(" \t")
    if len(value) > MAX_CELL:
        raise ValueError("CELL_TOO_LONG")
    if any((unicodedata.category(c) in {"Cc", "Cs"} and c not in "\n\t")
           or unicodedata.bidirectional(c) in {"RLE", "LRE", "RLO", "LRO", "PDF", "LRI", "RLI", "FSI", "PDI"}
           for c in value):
        raise ValueError("CONTROL_CHARACTER")
    escaped = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return MARKUP.sub(r"\\\1", escaped).replace("\t", "&#9;").replace("\n", "<br>")


def convert(payload) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"format", "text"}:
        raise ValueError("TEXT_AND_FORMAT_REQUIRED")
    fmt, text = payload["format"], payload["text"]
    if fmt not in ("csv", "tsv"):
        raise ValueError("CHOOSE_CSV_OR_TSV")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("TEXT_REQUIRED")
    try:
        if len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
            raise ValueError("TEXT_TOO_LARGE")
    except UnicodeError:
        raise ValueError("INVALID_UNICODE") from None
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""),
                        delimiter="," if fmt == "csv" else "\t", strict=True)
    lines = []
    width = rows = 0
    try:
        for record in reader:
            if not record or (len(record) == 1 and not record[0].strip()):
                continue
            if not lines:
                width = len(record)
                if not 2 <= width <= MAX_COLUMNS:
                    raise ValueError("HEADER_NEEDS_2_TO_16_COLUMNS")
                labels = [v.strip().casefold() for v in record]
                if not all(labels) or len(set(labels)) != width:
                    raise ValueError("HEADERS_MUST_BE_UNIQUE_AND_NONEMPTY")
            elif len(record) != width:
                raise ValueError(f"COLUMN_COUNT_AT_LINE_{reader.line_num}")
            if rows >= MAX_ROWS:
                raise ValueError("TOO_MANY_ROWS")
            lines.append("| " + " | ".join(_cell(cell) for cell in record) + " |")
            if len(lines) == 1:
                lines.append("| " + " | ".join(["---"] * width) + " |")
            else:
                rows += 1
    except csv.Error:
        raise ValueError(f"INVALID_QUOTING_AT_LINE_{reader.line_num}") from None
    if not rows:
        raise ValueError("DATA_ROW_REQUIRED")
    return {"markdown": "\n".join(lines), "rows": rows, "columns": width}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, body, status=200):
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if self.path != "/invoke":
            return self.reply({"error": "UNKNOWN_PATH"}, 404)
        if (self.headers.get("Origin") or self.headers.get("Transfer-Encoding")
                or self.headers.get_content_type() != "application/json"):
            return self.reply({"error": "LOCAL_JSON_REQUIRED"}, 400)
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or not re.fullmatch(r"[1-9][0-9]{0,5}", lengths[0]) or int(lengths[0]) > MAX_REQUEST:
            return self.reply({"error": "REQUEST_SIZE"}, 413)
        try:
            request = json.loads(self.rfile.read(int(lengths[0])).decode("utf-8"))
        except (ValueError, RecursionError):
            return self.reply({"error": "INVALID_JSON"}, 400)
        if not isinstance(request, dict) or request.get("skill") != SKILL:
            return self.reply({"error": "UNKNOWN_SKILL"}, 400)
        try:
            result = convert(request.get("payload"))
        except ValueError as exc:
            return self.reply({"ok": False, "error": str(exc)}, 422)
        self.reply({"ok": True, "result": result})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9021)
    args = parser.parse_args()
    with HTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"JSON  http://127.0.0.1:{server.server_port}/invoke  {SKILL}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
