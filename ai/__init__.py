"""The assistant: the model, the loop, and the tools it may call.

Modules, in the order a question passes through them:

``tools``     read-only lookups over the app's own endpoints, plus the two
              draft-only tools (plan changes, memory notes) that never write.
``chat``      the agent loop — the system prompt and the tool-call cycle.
``memory``    standing notes in a local ``ai_memory.md`` beside the database.
``backends``  where the model runs: llama.cpp in the bundle, Ollama for
              development, Anthropic as the control, behind one interface.
``runtime``   the model that ships with the app — where the runtime and the
              weights live, fetching them once, and which of the GPU and the
              CPU it ended up on.

They import downwards only — ``chat`` reads ``backends``, ``tools`` and
``memory``; ``backends`` reads ``runtime``; and nothing reads back up.
"""
