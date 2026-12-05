import json
import logging
from typing import Generator, Tuple, Optional, Dict, Any

logger = logging.getLogger(__name__)

class IncrementalJsonStreamParser:
    """
    Parses streamed chunks from Gemini's JSON mode output in real time.
    Yields answer token deltas as they are received so the frontend can
    render responses progressively with minimal Time-To-First-Token (TTFT).
    Once the answer field terminates, it buffers the rest and parses the
    final JSON payload containing cited_sources, follow_up_questions, etc.
    """

    def __init__(self):
        self.raw_buffer = ""
        self.in_answer_field = False
        self.answer_completed = False
        self.escaped = False
        self.accumulated_answer = []

    def feed(self, chunk: str) -> list[str]:
        """
        Feeds a newly arrived chunk from the LLM stream.
        Returns a list of unescaped text deltas that belong to the answer.
        """
        if not chunk:
            return []

        self.raw_buffer += chunk
        deltas = []

        if not self.in_answer_field:
            idx = self.raw_buffer.find('"answer"')
            if idx != -1:
                # Look for the opening quote of the answer string value
                colon_idx = self.raw_buffer.find(':', idx + 8)
                if colon_idx != -1:
                    quote_idx = self.raw_buffer.find('"', colon_idx + 1)
                    if quote_idx != -1:
                        self.in_answer_field = True
                        # Everything after the opening quote belongs to the answer string
                        unparsed_str = self.raw_buffer[quote_idx + 1:]
                        self.raw_buffer = self.raw_buffer[:quote_idx + 1] # preserve for final JSON
                        return self._process_answer_slice(unparsed_str)
            return []

        if self.in_answer_field and not self.answer_completed:
            return self._process_answer_slice(chunk)

        return []

    def _process_answer_slice(self, text_slice: str) -> list[str]:
        cur_chars = []
        i = 0
        while i < len(text_slice):
            ch = text_slice[i]
            if self.escaped:
                if ch == 'n':
                    cur_chars.append('\n')
                elif ch == 't':
                    cur_chars.append('\t')
                elif ch == 'r':
                    cur_chars.append('\r')
                elif ch == '"':
                    cur_chars.append('"')
                elif ch == '\\':
                    cur_chars.append('\\')
                elif ch == '/':
                    cur_chars.append('/')
                elif ch == 'u' and i + 4 < len(text_slice):
                    try:
                        unicode_char = chr(int(text_slice[i+1:i+5], 16))
                        cur_chars.append(unicode_char)
                        i += 4
                    except Exception:
                        cur_chars.append('\\u')
                else:
                    cur_chars.append('\\' + ch)
                self.escaped = False
                i += 1
            elif ch == '\\':
                self.escaped = True
                i += 1
            elif ch == '"':
                # Reached closing quote of answer string
                self.answer_completed = True
                self.in_answer_field = False
                break
            else:
                cur_chars.append(ch)
                i += 1

        if cur_chars:
            delta = "".join(cur_chars)
            self.accumulated_answer.append(delta)
            return [delta]
        return []

    def get_full_answer(self) -> str:
        return "".join(self.accumulated_answer)

    def get_raw_json(self) -> str:
        return self.raw_buffer
