# Model Provisioning

Models are **never committed to Git**. During ISO builds, `llm/scripts/fetch_model.sh` and `voice/scripts/fetch_voice_models.sh` download pinned upstream models and verify exact Hugging Face LFS SHA-256 digests:

| Artifact | Preset / Role | Size | Verified SHA-256 | License |
| :--- | :--- | ---: | :--- | :--- |
| `qwen2.5-1.5b-instruct-q4_k_m.gguf` | Default LLM (`qwen2.5-1.5b`) | `1,117,320,736` B | `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` | Apache-2.0 |
| `Qwen3-0.6B-Q8_0.gguf` | Slim LLM (`qwen3-0.6b`) | `639,446,688` B | `9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031` | Apache-2.0 |
| `ggml-tiny.en.bin` | Offline STT (`whisper.cpp`) | `77,704,715` B | `921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f` | MIT |
| `en_GB-alan-medium.onnx` | Offline TTS (`piper`) | `63,221,984` B | `149984ff0aedb53d9d5a0051f5ce5d0532bca5237d7a8f16ec624d4d98904dd1` | MIT / verify dataset attribution |
