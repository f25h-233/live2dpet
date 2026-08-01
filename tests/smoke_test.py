"""Quick smoke test for LLM backend modules — no pytest needed."""
from llm_backend.engine import LLMResponse

# Test JSON parsing
r = LLMResponse.from_json('{"emotion": "happy", "reply": "你好呀！"}')
assert r.emotion == "happy"
assert r.reply == "你好呀！"
print("JSON parse: OK")

# Test emotion prefix
r = LLMResponse.from_json("[EMOTION: excited] 太棒了！")
assert r.emotion == "excited"
assert r.reply == "太棒了！"
print("Emotion prefix: OK")

# Test markdown code block
r = LLMResponse.from_json('```json\n{"emotion": "gentle", "reply": "hi"}\n```')
assert r.emotion == "gentle"
print("Markdown JSON: OK")

# Test fallback
r = LLMResponse.from_json("plain text")
assert r.emotion == "neutral"
print("Fallback: OK")

# Test personality
from llm_backend.personality import get_personality, build_system_prompt

p = get_personality("tsundere")
assert p.name == "tsundere"
print("Personality lookup: OK")

prompt = build_system_prompt(p, "TestPet")
assert "TestPet" in prompt
assert "emotion" in prompt
assert "reply" in prompt
print("System prompt: OK")

# Test history
from llm_backend.history import ConversationHistory, HistoryManager

h = ConversationHistory("test", max_messages=4, summarization_enabled=True)
h.add_user_message("你好")
h.add_assistant_message("你好呀~")
assert len(h.messages) == 2
print("History: OK")

# Test trimming
for i in range(8):
    h.add_user_message(f"msg{i}")
assert len(h.messages) == 4
assert h.summary != ""
print("Trimming + summarization: OK")

# Test HistoryManager
mgr = HistoryManager(max_messages=20)
s = mgr.get_session("s1")
assert mgr.session_count == 1
print("HistoryManager: OK")

print("\n=== All smoke tests passed! ===")
