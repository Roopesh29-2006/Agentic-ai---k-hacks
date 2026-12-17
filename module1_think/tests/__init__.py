# Tests never read or write the saved-answers file, and never see a Groq key.
from module1_think import ai

ai.SAVED_PATH = None
ai._saved = {}
ai._groq_key = lambda: None
