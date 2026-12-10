import re
from dataclasses import dataclass, field

# Qwen | Gemma
END_OF_REASONING = re.compile(r"</think>|<channel\|>")


@dataclass
class TokenLog:
    tokens: list = field(default_factory=list)
    text: str = ""

    def append(self, tokens, text):

        self.tokens += tokens
        self.text += text

    def answer(self):

        return END_OF_REASONING.split(self.text)[-1].strip()
