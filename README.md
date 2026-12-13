# Living Hermes (`living-hermes`)

Always-on proactivity and configurable autonomy plugin for **Hermes Agent v0.22+**.

## Architecture ("Compile-Once, Decide-Fast, Act-Deep")
1. **Layer 0 — Zero-LLM Universal Ingestion:** Dynamically detects added/removed MCPs & tools in Hermes (`CapabilityWatcher`), compiles read-only declarative probes once (`ProbeCompiler`), polls deltas with 0 LLM tokens (`ProbeRunner`), and merges them with omnichannel conversation hooks into a unified `SignalBus` and `OpenLoopManager` backed by Hermes's native memory (including Holographic).
2. **Layer 1 — System 1 Decision Layer (Jev):** Uses `ContextPacker` (strict `<= 1500` char budget) to send compact, high-signal context to **Jev (`typesafe-sdk`)** for fast calibrated `Choice`/`Score`/`Noul` triage and per-category autonomy policy gating (with resilient fallback).
3. **Layer 2 — System 2 Investigator & Omnichannel Delivery:** Wakes Hermes's full tools only when Jev approves, synthesizes concise, high-signal findings with explicit uncertainty and self-follow-ups, executes authorized actions with immutable audit logging, and delivers/learns across all connected Hermes Gateway channels.

## VPS Installation & Validation

```bash
# 1. Install into Hermes Agent (v0.22+)
hermes plugins install /path/to/living-hermes
hermes plugins enable living-hermes

# 2. Validate catalog compliance & health
hermes plugins validate /path/to/living-hermes --install-deps
hermes plugins doctor

# 3. Configure TYPESAFE_API_KEY in ~/.hermes/.env (optional; falls back gracefully if unset)

# 4. One-step setup (starts safely in Shadow Mode)
hermes living setup
hermes living shadow

# 5. Go live when ready
hermes living mode live
```

## Local Testing

```bash
python -m pytest -v
```
## Memória em segundo plano

O Living Hermes resolve o perfil pelo `get_hermes_home()` do Hermes. A consulta tenta `fact_store.search` com o assunto do sinal, combina os resultados com trechos de USER.md e MEMORY.md e limita o contexto da investigação a 1.500 caracteres. O perfil enviado à triagem reserva espaço para as três fontes dentro de 250 caracteres. O investigador pode usar `session_search` quando a ferramenta está disponível.

Para Holographic com escopo de perfil e banco padrão, o plugin pode ler `memory_store.db` em modo somente leitura. A busca local ordena fatos por palavras em comum quando a ferramenta não retorna resultados. Essa alternativa não executa a recuperação HRR. Não há leitura direta de bancos personalizados nem de fatos com escopo de usuário, chat ou tópico.

A varredura diária lê até 10.000 caracteres de cada arquivo e 11.800 dos fatos mais recentes (até 500 registros acima ou no limite de confiança). O conteúdo selecionado pode seguir para o modelo configurado no Hermes. Com o mesmo hash, a etapa de extração é pulada. Os registros de log `living_hermes.memory` indicam a fonte e a quantidade de resultados sem incluir o texto das consultas ou dos fatos.

Para verificar a integração, procure `memory query` nos logs após uma investigação. `source=fact_store` indica que o provedor retornou fatos. `source=sqlite` indica uso da busca local. `source=none` ainda permite contexto dos arquivos nativos. O espelhamento de novas adições no Holographic não importa o histórico anterior.
