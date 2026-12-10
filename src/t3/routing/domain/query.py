from dataclasses import dataclass


@dataclass(frozen=True)
class Query:
    messages: list
    max_tokens: int
    thinking: bool

    def last_message(self):

        return self.messages[-1]["content"]
