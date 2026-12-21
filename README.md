# Colab GPU + Modelos — Gerenciador (fork)

Fork de **[nazdridoy/nazOllama_colab_API](https://github.com/nazdridoy/nazOllama_colab_API)** (MIT), adaptado para:

- rodar modelos em uma **GPU T4 16 GB do Google Colab** (plano Google AI Pro);
- guardar os modelos no **Google Drive** (sua cota de 5 TB), não no disco efêmero;
- expor uma **API OpenAI-compatible `/v1`** com chave de acesso;
- **interface web** para: conectar o Drive, enviar/baixar modelos, selecionar qual usar, ligar/desligar a GPU.

## Política de modelos

**Apenas modelos sem censura (abliterated/uncensored).** O recomendado para esta GPU T4 16 GB é:

- `huihui-ai/Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1.gguf` — **12,1 GB**, 256k de contexto, versão **abrilada e especializada em código/agente**. Cabe com folga para 64k de KV cache.

A interface já vem com essa URL e esse nome preenchidos. O envio é direto: HuggingFace → Google Drive, sem baixar no Mac.

Depois de selecionar o `.gguf` na interface e ligar o Colab, o notebook cria o modelo no Ollama com a tag `local:Huihui-Qwen3.8-27B-Coder390-EfficientThink-abliterated-IQ3_S1` (sem `.gguf`) e `num_ctx=65536`. É esse nome que você envia no campo `model` da API `/v1/chat/completions`.

## Estrutura

```
app.py                  interface web (http://localhost:8099)
gdrive.py               OAuth + Drive: listar, enviar, baixar modelos
colabctl.py             Colab REST API: listar/encerrar runtimes
templates/index.html    interface
notebooks/              notebook adaptado, rodado dentro do Colab
config.json             modelo selecionado + chave da API (gerado, não versionado)
.env                    OAuth do Google (você fornece, não versionado)
token.json              sessão autorizada (gerado, não versionado)
```

## Preparação única (doc atual — 21/12/2026)

Seu cliente do tipo **Computador / Desktop app** está correto: a doc oficial diz que **Desktop app não tem campo de URL**, nem na criação nem na edição. **Você não precisa cadastrar URL em lugar nenhum.** O app usa o fluxo *loopback* padrão: a biblioteca abre o navegador e escuta numa porta livre em `127.0.0.1` por conta própria.

1. **Habilite as APIs no mesmo projeto:** abra https://console.cloud.google.com/apis/library, busque e habilite **Google Drive API** e **Colab API**.
2. **Público-alvo e escopos** (se o projeto estiver em modo *External*):
   - **Público-alvo** → adicione seu e-mail como **usuário de teste**;
   - **Acesso a dados** → confira os escopos `https://www.googleapis.com/auth/drive` e `https://www.googleapis.com/auth/colaboratory` (o app os pede automaticamente). O escopo do Colab é obrigatório para ligar/desligar runtimes pela interface.
   - Alternativa recomendada para uso pessoal: **Personal mode** (https://console.cloud.google.com/auth/overview/personal) — cria o cliente em uma etapa, sem verificação e sem a expiração de 7 dias do token de teste.
3. **Credenciais:** na raiz do repositório, crie **`.env`** (está no `.gitignore`) com o que está no seu cofre de senhas:

```
GOOGLE_ONE_API_AUTH_CLIENT_ID=seu_client_id
GOOGLE_ONE_API_AUTH_CLIENT_SECRET=seu_client_secret
```

> O app usa PKCE automaticamente (biblioteca `google-auth-oauthlib`), como exige a doc atual para apps desktop. Você **não precisa** colar esses segredos no chat.

> O JSON do OAuth client que chegou a entrar em um commit local foi removido e o push foi bloqueado antes de sair do seu computador. Se quiser, rotacione o secret no Console por precaução.

## Como usar

```bash
./run.sh
```

Abre http://localhost:8099 no navegador padrão.

Na interface:

1. **Conectar Google** — abre seu navegador para autorizar Drive + Colab (faça login com a conta do Google AI Pro/Jio).
2. **Enviar modelo para o Drive** — escolha um arquivo local (GGUF/Safetensors/etc.).
   Ou **Atualizar lista** e **Baixar** para trazer um modelo do Drive para a pasta `downloads/`.
3. Clique no nome do modelo na lista para **selecioná-lo**.
4. **Gerar chave** + **Salvar configuração**.
5. **Ligar GPU e abrir Colab** — a interface gera o notebook já com o modelo e a chave, sobe para o Drive e abre no Colab. Rode as células em ordem e autorize o Drive quando pedir.
6. Copie a **BASE URL** e a **API KEY** impressas pelo notebook e use em qualquer agente.
7. **Desligar GPU (economizar cota)** — encerra os runtimes ativos pela API do Colab.

> A URL do túnel muda a cada execução. Atualize seus clientes com a nova BASE URL.

## Observações

- O endpoint exposto pelo notebook é `<URL do túnel>/v1`, com `Authorization: Bearer <API KEY>`.
- O túnel é configurável no notebook (Cloudflare/ngrok/localtunnel).
- Enquanto o runtime estiver ligado, compute units são consumidos. Desligue quando terminar.
- `credentials.json`, `token.json` e `config.json` estão no `.gitignore` — nunca commite suas credenciais.
