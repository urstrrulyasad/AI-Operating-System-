# Hardware Requirements

| Tier | CPU | RAM | Storage | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **Exploratory Minimum** | Dual-core `x86_64` (SSE4.2) | 4 GB | 8 GB USB | Use `qwen3-0.6b` preset (`Q8_0`, ~640 MB) |
| **Primary Target (Recommended)** | Quad-core `x86_64` (AVX2/FMA) | **8 GB** | 8 GB+ USB | Default `qwen2.5-1.5b` (`Q4_K_M`, ~1.1 GB weights / ~1.84 GB `VmRSS`) |
| **High Performance** | 6–8+ core `x86_64` (AVX2) | 16 GB | 16 GB+ USB | Smooth multitasking alongside browser & voice |

No dedicated GPU is required. All AI inference (`llama.cpp`, `whisper.cpp`, `piper`) executes offline on CPU.
