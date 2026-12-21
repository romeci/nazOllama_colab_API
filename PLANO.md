# Plano definitivo — GPU T4 16 GB + API abliterated

## Fatos (pesquisados, não suposições)

| Fato | Valor / fonte |
|---|---|
| GPU | NVIDIA Tesla T4, 15.360 MiB (16 GB) — confirmado por `nvidia-smi` no runtime |
| Modelo escolhido | `MegaPanchamZ/Qwen3.8-9B-abliterated-25-GGUF`, arquivo `Qwen3.8-9B-abliterated-25.Q4_K_M.gguf` |
| Tamanho do arquivo | **5.629.108.864 bytes** (5,6 GB) — confirmado na API do HuggingFace |
| Folga de VRAM | ~10 GB para KV cache e buffers → **64k de contexto com folga** |
| Por que não 27 B | Qwen3.8-27B IQ3_S = 12,1 GB, deixa ~3 GB; Unsloth recomenda 17 GB+; 64k fica apertado e lento |
| Servidor | Ollama (OpenAI-compatible `/v1/chat/completions`, `/v1/models`) |
| Tag do modelo | `local:Qwen3.8-9B-abliterated-25` |
| Contexto | `num_ctx=65536` no Modelfile |
| Armazenamento | Modelo persiste no Google Drive; a VM copia via Drive API (`alt=media`) usando token OAuth |
| Túnel | `localtunnel` (`*.loca.lt`) — Cloudflare quick tunnel devolveu **HTTP 530** em requisições longas |
| Header do túnel | `bypass-tunnel-reminder: true` no provider do OpenCode |
| OpenCode | Provider `colab` (openai-compatible), discovery `openai`, tools `true`, contexto 65536, output 8192 |
| Política | `provider.use=colab allow` adicionada nas políticas gerenciadas do sistema |

## Fluxo único (sem variações)

1. Upload do GGUF para o Drive (direto da URL, sem passar pelo Mac).
2. `Ligar GPU` → reaproveita VM existente (restart-kernel), instala só o que falta,
   copia o GGUF do Drive para a VM, cria o modelo no Ollama, sobe proxy e túnel,
   publica a URL no log e no dashboard.
3. Dashboard escreve a URL automaticamente no `opencode.json`.
4. `Desligar GPU` → encerra a sessão e limpa o estado.

## Estado final esperado

- `GET <URL>/v1/models` → `local:Qwen3.8-9B-abliterated-25`
- OpenCode: `colab/local:Qwen3.8-9B-abliterated-25`, 64k, sem senha.
