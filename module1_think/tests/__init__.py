# Tests never read or write the saved-answers file (data/ai_cache.json), and never see a Groq key.
from module1_think import ai

ai.CACHE_PATH = None
ai._cache = {}
ai._groq_key = lambda: None
