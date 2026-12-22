"""Half-duplex turns for OpenAI Live when the client plays spoken replies."""

from __future__ import annotations

from collections import deque


class SpokenTurns:
    # The client has no playback acknowledgement. Allow extra time for the
    # device buffer, room echo and the last incoming microphone packet.
    TAIL = 0.55

    def __init__(self) -> None:
        self.responding = False
        self.play_until = 0.0
        self.listen_after = 0.0
        self.has_input = False
        self.speech_id = ""
        self.answered: deque[str] = deque(maxlen=64)
        self.pending: set[str] = set()
        self.continue_after_tools = False
        self.spoke = False

    def listening(self, now: float) -> bool:
        return not self.responding and now >= self.listen_after

    def speech_started(self, item_id: str, now: float) -> None:
        self.speech_id = item_id if self.listening(now) else ""

    def accept(self, item_id: str, now: float) -> bool:
        # A late server event must not reopen a turn without fresh mic audio.
        if not item_id or item_id != self.speech_id or not self.listening(now):
            return False
        self.speech_id = ""
        if not self.has_input or item_id in self.answered:
            return False
        self.answered.append(item_id)
        return True

    def begin(self) -> None:
        self.responding = True
        self.has_input = False
        self.speech_id = ""
        self.spoke = False
        self.pending.clear()
        self.continue_after_tools = False

    def playback(self, size: int, now: float) -> None:
        # Deltas can arrive much faster than the speaker plays them. A gap
        # between deltas also must not open the mic before response.done.
        if size:
            self.responding = True
            self.spoke = True
            self.play_until = max(now, self.play_until) + size / (2 * 24000)
            self.listen_after = self.play_until + self.TAIL

    def done(self, status: str, now: float) -> None:
        self.responding = False
        if status == "cancelled" and self.spoke:
            # The client flushes queued buffers when interrupted.
            self.play_until = now
            self.listen_after = now + self.TAIL
        if self.spoke or status != "completed":
            self.continue_after_tools = False
            self.pending.clear()

    def tool_started(self, call_id: str) -> None:
        # Parallel calls may finish before or after response.done. Only a
        # silent tool round needs a single follow-up after the last result.
        if self.responding and call_id:
            self.pending.add(call_id)
            self.continue_after_tools = True

    def tool_finished(self, call_id: str, cancelled: bool) -> None:
        if call_id in self.pending:
            self.pending.remove(call_id)
            if cancelled:
                self.continue_after_tools = False

    def needs_continuation(self) -> bool:
        return self.continue_after_tools and not self.pending and not self.responding
