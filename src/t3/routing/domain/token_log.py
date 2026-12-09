from dataclasses import dataclass, field


@dataclass
class TokenLog:
    tokens: list = field(default_factory=list)
    text: str = ""

    def append(self, tokens, text):

        self.tokens += tokens
        self.text += text

    def answer(self):

        return self.text.rpartition("</think>")[2].strip()
