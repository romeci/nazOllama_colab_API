# Colab GPU + Modelos — Gerenciador (fork)

Fork de **[nazdridoy/nazOllama_colab_API](https://github.com/nazdridoy/nazOllama_colab_API)** (MIT), adaptado para:

- rodar modelos em uma **GPU T4 16 GB do Google Colab** (plano Google AI Pro);
- guardar os modelos no **Google Drive** (sua cota de 5 TB), não no disco efêmero;
- expor uma **API OpenAI-compatible `/v1`** com chave de acesso;
- **interface web** para: conectar o Drive, enviar/baixar modelos, selecionar qual usar, ligar/desligar a GPU.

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

Seu cliente do tipo **Computador / Desktop app** está correto: a documentação oficial diz que **não aparece campo de URL na criação** para esse tipo. Isso é normal, não está faltando nada.

1. **Habilite as APIs no mesmo projeto:** abra https://console.cloud.google.com/apis/library, busque e habilite **Google Drive API** e **Colab API**.
2. **Cadastre a URL de retorno no cliente já criado:**
   - https://console.cloud.google.com/auth/clients
   - clique no **lápis** ao lado do cliente `gpu`;
   - em **URIs de redirecionamento autorizados**, adicione `http://localhost:8099/oauth2callback` (ou `http://127.0.0.1:8099/oauth2callback`) e salve.
   - A propagação pode levar alguns minutos.
   - Se esse campo **não existir** no seu cliente Desktop, me avise — trocamos para um cliente do tipo **Web application**, onde o campo aparece na criação.
3. **Público-alvo e escopos** (se o projeto estiver em modo *External*):
   - **Público-alvo** → adicione seu e-mail como **usuário de teste**;
   - **Acesso a dados** → confira os escopos `https://www.googleapis.com/auth/drive` e `https://www.googleapis.com/auth/cloud-platform` (o app os pede automaticamente).
   - Alternativa recomendada para uso pessoal: **Personal mode** (https://console.cloud.google.com/auth/overview/personal) — cria o cliente em uma etapa, sem verificação e sem a expiração de 7 dias do token de teste.
4. **Credenciais:** na raiz do repositório, crie **`.env`** (está no `.gitignore`) com o que está no seu cofre de senhas:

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
