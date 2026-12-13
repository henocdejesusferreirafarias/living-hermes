<div align="center">

# Living Hermes

**Um plugin para o Hermes Agent que acompanha o que você começou e sabe quando retomar a conversa.**

[Instalação](#instalação) · [Como funciona](#como-funciona) · [Comandos](#comandos) · [Operação](docs/operacao.md) · [Monitoramento](docs/monitoramento.md)

Hermes Agent 0.22+ · Python 3.11+ · SQLite · Jev e Holographic opcionais

</div>

---

Imagine que você comentou na segunda que estava esperando abrir uma inscrição. Na quarta, o Hermes encontra o edital e volta à conversa.

> Lembra da bolsa de pesquisa que você queria acompanhar? Saiu o edital. As inscrições fecham na sexta e agora pedem uma carta do orientador. Quer que eu separe os requisitos?

E se ele encontrar na quinta a mesma informação que já te passou? **O resultado esperado é silêncio.**

Esse exemplo ilustra como o Living Hermes combina conversas, memória e consultas em segundo plano. O que ele consegue descobrir depende das ferramentas disponíveis no seu Hermes e das fontes que elas alcançam.

## O que ele acompanha

| Ponto de partida | O que o Living Hermes pode fazer |
| --- | --- |
| **Uma conversa** | Guardar uma pendência, escolher quando revisitá-la e conferir se você já resolveu. |
| **Um evento novo** | Detectar um e-mail, cruzá-lo com uma tarefa em aberto e avaliar se merece sua atenção. |
| **Um interesse recorrente** | Relacionar conversas de dias diferentes, acompanhar decisões e procurar uma mudança que ajude no próximo passo. |
| **Uma reação sua** | Ajustar o nível de detalhe, reduzir a frequência e considerar os horários em que você costuma responder. |

## Instalação

Em um ambiente com o Hermes Agent instalado, clone o projeto e registre o plugin.

```bash
git clone https://github.com/henocdejesusferreirafarias/living-hermes.git
cd living-hermes
hermes plugins install "$PWD"
hermes plugins enable living-hermes
hermes plugins validate "$PWD" --install-deps
hermes plugins doctor
```

### Primeiro teste

Comece em **`shadow`**. Nesse modo o plugin simula entregas. Ainda pode consultar serviços reais, ler dados e consumir inferências. Confira as permissões das integrações antes do primeiro ciclo.

```bash
hermes living mode shadow
hermes living setup
hermes living status
hermes living probes
hermes living shadow
```

O `setup` força uma varredura das ferramentas e executa um ciclo. `probes` lista os monitores criados. `shadow` mostra os eventos simulados recentes e pode estar vazio no início.

### Ativar iniciativas privadas

Por padrão, as entregas seguem o último canal ativo. Para usar reflexões espontâneas, objetivos e perfil adaptativo, fixe uma conversa privada. Exemplo de opções do plugin no Hermes, com uma chave de sessão fictícia.

```yaml
mode: shadow
timezone: America/Sao_Paulo
routing_strategy: pinned
pinned_channel: "agent:main:telegram:dm:123456"
```

Use a chave exata da sua sessão com `:dm:`. Mantenha o gateway em execução para os ciclos em segundo plano. Confira o destino na configuração, o modo com `/living status` e o estado das reflexões com `/living mind`.

Quando quiser receber mensagens e permitir ações conforme as políticas configuradas, execute `hermes living mode live`. Para interromper os ciclos, use `/living pause`.

## Como funciona

```mermaid
flowchart TD
    A[Ferramentas e integrações] --> B[Receitas de consulta]
    B --> C[Coleta periódica e deduplicação]
    C --> D[Triagem de sinais]
    E[Conversas] --> D
    E --> F[Planejamento de retomadas]
    E --> G[Reflexão e objetivos]
    G --> H[Revisão da intenção]
    F --> H
    D --> I[Investigação]
    H --> I
    H --> J[Pergunta contextual]
    I --> K{Vale interromper?}
    K -->|Sim| L[Fila de entrega]
    J --> L
    K -->|Ainda não| M[Adiar ou encerrar]
    L --> N[Gateway do Hermes]
```

### Consultar sem chamar o modelo a cada rodada

O plugin usa o modelo para selecionar ferramentas e montar uma **receita de consulta**. A receita descreve qual ferramenta chamar, quais argumentos passar e onde encontrar os itens na resposta. Depois de validada, ela fica salva no SQLite.

O Python executa as consultas seguintes, extrai campos e descarta IDs já vistos. Essa parte dispensa inferência do plugin. A integração consultada ainda pode cobrar pelo acesso. A seleção, a compilação, o reparo e a análise dos eventos têm custos próprios.

Se a fonte devolver o item outra vez, o monitor compara os campos acompanhados e identifica alterações mesmo com o mesmo ID. Veja [como as receitas funcionam e onde estão os limites](docs/monitoramento.md).

### Criar um monitor a partir de um objetivo

Autorize uma fonte pública pelo terminal. Exemplo para publicações da UEMA.

```bash
hermes living sensors add uema uema.br
hermes living sensors sources
```

Com o canal privado fixado e o plugin em `live`, uma frase como “Estou esperando abrir o edital de intercâmbio da UEMA” pode iniciar o acompanhamento. O Hermes procura uma página do domínio autorizado e registra os links atuais como referência. Quando aparece uma publicação, revisa o objetivo e tenta confirmar a fonte antes de falar. Também pode criar monitores a partir dos objetivos consolidados à noite.

Veja [fontes, requisitos e intervalos](docs/monitoramento.md#objetivos-e-fontes-públicas). Para remover a autorização, use `hermes living sensors remove uema`.

### Decidir quando investigar

O Jev é opcional. Para usá-lo, configure `TYPESAFE_API_KEY` no ambiente do Hermes. Se o serviço estiver indisponível, regras locais assumem a triagem. O planejamento, as reflexões e a investigação usam o modelo disponibilizado pelo Hermes.

O investigador pode buscar evidências, consultar o histórico e comparar o resultado com respostas anteriores. Uma pergunta social pode fazer sentido sem uma notícia externa. Já uma pesquisa espontânea precisa obter evidência de leitura para prosseguir.

### Manter continuidade

Durante o dia, o Hermes pode escolher um assunto para revisitar depois de pelo menos 30 minutos sem conversa no canal fixado. À noite, procura padrões em falas de dias diferentes e atualiza objetivos. A consolidação noturna não envia mensagens.

A memória nativa funciona com `USER.md` e `MEMORY.md`. Com Holographic, o plugin também pode consultar fatos. [Veja como conferir a fonte usada e os limites de contexto](docs/operacao.md#memória-em-segundo-plano).

## Ritmo padrão

| Controle | Valor inicial |
| --- | --- |
| Ciclo do agendador | 60 segundos. Cada monitor tem seu próprio intervalo. |
| Reflexões diurnas | Uma entre 8h e 14h e outra entre 14h e 21h, com intervalo mínimo de 4h |
| Consolidação noturna | Uma entre 1h e 7h |
| Iniciativas espontâneas | Até 2 por dia, com pelo menos 4h entre envios |
| Investigação espontânea | Até 5 passos, incluindo a conclusão |
| Investigação comum | Até 6 passos |
| Notificações | 8 por dia, com até 2 adicionais para urgências |
| Horário de silêncio | 22h30 às 7h30 no fuso configurado |

O Hermes pode ficar em silêncio mesmo com orçamento disponível. As retomadas combinadas e os eventos das integrações têm origem própria. Para compromissos com hora exata, use o cron do Hermes.

## Comandos

| Quero… | Comando |
| --- | --- |
| Ver o estado do plugin e seus monitores | `/living status` · `/living probes` |
| Ver saúde, próximas consultas e métricas | `/living sensors` |
| Entender por que algo ainda não chegou | `/living queues` · `/living loops` |
| Encerrar uma pendência ou silenciar o tema | `/living resolve ID` · `/living mute ID` |
| Consultar reflexões e uso registrado do modelo | `/living mind` |
| Desligar ou retomar as reflexões | `/living mind off` · `/living mind on` |
| Consultar ou encerrar objetivos | `/living objetivos` · `/living objetivos encerrar ID` |
| Ajustar o tom ou a frequência | `/living perfil informal` · `/living perfil leve` |
| Avaliar uma mensagem | `/living feedback` · `/living feedback menos ID` |
| Aprovar ou recusar uma ação | `/living approve apr-ID` · `/living reject apr-ID` |
| Consultar ações registradas | `/living audit` |
| Pausar ou retomar o plugin | `/living pause` · `/living resume` |

## Autonomia e privacidade

- **Aprovações.** Por padrão, envios externos exigem confirmação e ações destrutivas são negadas. Aprove pelo ID no canal de entrega. Em grupos, o canal não identifica a pessoa que respondeu.
- **Dados.** O SQLite do perfil mantém sinais, pendências, filas, preferências e objetivos. Trechos de conversas, memórias e respostas de ferramentas podem chegar aos modelos configurados. Pesquisas externas podem revelar termos ao provedor.
- **Controle.** `/living perfil off` pausa o aprendizado de comunicação. `/living perfil reset` limpa esse histórico e restaura as preferências. Esses comandos não apagam a memória do Hermes.

[Guia de operação](docs/operacao.md) · [Configuração e limites](living_hermes/config.py) · [Manifesto do plugin](plugin.yaml)

## Desenvolvimento

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
```

Comece pelo [registro no Hermes](__init__.py) e pelo [agendador](living_hermes/scheduler.py). Os testes de [monitoramento](tests/test_probes.py), [reflexão](tests/test_cognition.py) e [continuidade](tests/test_continuity.py) mostram os principais fluxos com dados simulados.
