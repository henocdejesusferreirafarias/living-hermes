# Operação do Living Hermes

[Voltar ao README](../README.md)

## Memória em segundo plano

O Living Hermes resolve o perfil pelo `get_hermes_home()` do Hermes. A consulta tenta `fact_store.search` com o assunto do sinal, combina os resultados com trechos de USER.md e MEMORY.md e distribui o espaço entre as fontes disponíveis, reaproveitando sobras. O limite de memória inicial por investigação é 6.000 caracteres. A reflexão diurna recebe até 2.400 caracteres de memória temática. O perfil geral tem até 900 caracteres e pode encolher para caber no estado da triagem (4.000 caracteres por padrão). Esses limites abrangem trechos de memória, além dos quais o modelo recebe outros dados como o sinal e as consultas realizadas. O investigador pode usar `session_search` quando a ferramenta está disponível.

Para Holographic com escopo de perfil e banco padrão, o plugin pode ler `memory_store.db` em modo somente leitura. A busca local ordena fatos por palavras em comum quando a ferramenta não retorna resultados. Essa alternativa não executa a recuperação HRR. Não há leitura direta de bancos personalizados nem de fatos com escopo de usuário, chat ou tópico.

A varredura diária lê até 10.000 caracteres de cada arquivo e 11.800 dos fatos mais recentes (até 500 registros acima ou no limite de confiança). O conteúdo selecionado pode seguir para o modelo configurado no Hermes. Com o mesmo hash, a etapa de extração é pulada. Os registros de log `living_hermes.memory` indicam a fonte e a quantidade de resultados sem incluir o texto das consultas ou dos fatos.

Para verificar a integração, procure `memory query` nos logs após uma investigação. `source=fact_store` indica que o provedor retornou fatos. `source=sqlite` indica uso da busca local. `source=none` ainda permite contexto dos arquivos nativos. O espelhamento de novas adições no Holographic não importa o histórico anterior.

## Retomadas e aprovações

O Living Hermes agrupa até oito turnos do mesmo canal para planejar em segundo plano, a partir de 45 segundos após o primeiro turno. O modelo configurado pelo Hermes recebe os trechos recentes e as intenções ativas daquele canal. Pode propor até três retomadas por lote, ajustar horários, cancelar ou ficar em silêncio. A janela máxima é de 90 dias. A verificação acontece no próximo ciclo disponível e respeita o horário de silêncio. Para compromissos com hora exata use o cron do Hermes.

Antes de falar, o agente reavalia as conversas recentes e as memórias relevantes. Uma retomada social pode fazer uma pergunta sem notícia externa. Uma investigação usa ferramentas de leitura e depende da avaliação de novidade do modelo e de filtros locais. A entrega encerra a intenção. A fila e os horários sobrevivem ao reinício. O limite padrão de `budgets.max_planning_calls_per_day` é 24 chamadas por dia UTC, compartilhadas entre planejamento e reavaliação. Zero desativa ambos. As investigações e notificações mantêm seus próprios limites. No modo shadow as retomadas simuladas também são encerradas.

- `/living loops` mostra IDs e horários locais. Use `/living resolve loop-ID` para encerrar ou `/living mute loop-ID` para silenciar o tema. Com mais de uma pendência, “já resolvi” pede identificação.
- Aprovações expiram em 24 horas. Confirme no canal de entrega com `pode fazer apr-ID` ou `/living approve apr-ID`. Recuse com `cancelar apr-ID` ou `/living reject apr-ID`. Uma resposta sem ID não executa ações.
- O identificador do canal protege contra respostas em outro chat. Não distingue pessoas no mesmo grupo. Use um canal privado para aprovações.
- O registro da aprovação é consumido antes da execução para impedir repetição. Se houver falha, confira `/living audit` antes de solicitar nova tentativa.

## Filas de entrada e saída

O comando `/living queues` mostra contagens por estado e motivos de adiamento, sem conteúdo de mensagens. O SQLite do perfil guarda os eventos novos e os avisos pendentes. A instalação não reprocessa o histórico anterior.

- Entrada. A coleta registra o item e seu sinal na mesma transação. O ciclo lê até 32 eventos. Agrupa até quatro sinais pendentes do mesmo canal em uma janela de 15 minutos quando compartilham um código de tarefa (ABC-123) ou URL de issue ou PR do GitHub. Conversas continuam com triagem imediata e planejamento em lote. Aprovações não passam pelo agrupamento.
- Saída. O prazo é de até 24 horas, limitado pela validade da pendência e da aprovação. Avisos comuns têm intervalo mínimo de cinco minutos por canal principal. Urgências podem usar a reserva configurada. Antes de entregar, o sistema verifica silêncio, limites, assunto silenciado, destino e validade. Uma atualização substitui um aviso comum ainda pendente da mesma pendência. Um pedido de aprovação só é habilitado quando o gateway aceita o envio.
- Recuperação. Eventos interrompidos antes de efeitos externos podem voltar após dez minutos. Uma recusa explícita do gateway permite até três novas tentativas após 2, 4 e 8 minutos. Uma falha ambígua durante o envio ou a execução fica em estado uncertain para conferência manual. O estado sent indica aceite pelo gateway, sem garantia de leitura ou confirmação de cada destinatário em uma transmissão. O modo shadow não envia nem libera a fila live.
- Custo. Consultar as filas não chama modelos. Uma descoberta adiada por restrições de horário ou limite pode passar por nova avaliação do Jev antes da entrega. O conteúdo de uma mensagem concluída, cancelada ou expirada é removido da fila de saída.

## Heartbeat, curiosidade e Dreaming

Use `/living mind` no canal privado fixado para consultar as reflexões do dia e as chamadas concluídas pelo modelo do Hermes. /living mind off interrompe essa camada e encerra as intenções espontâneas pendentes. /living mind on permite novas reflexões sem restaurar as canceladas. O restante do plugin continua funcionando. O modo shadow mantém a simulação da entrega, mas pode consumir inferências.

O mesmo modelo principal configurado no Hermes faz as reflexões. Os tokens são os informados pela interface de modelos do Hermes desde esta atualização. A contagem não representa o percentual da cota. Chamadas diretas ao Jev e chamadas fora do plugin não fazem parte desse indicador.

- A reflexão exige roteamento pinned com sessão privada contendo :dm:. O plugin aguarda ao menos 30 minutos sem conversa naquele canal e prioriza o trabalho já pendente.
- Há uma janela das 8h às 14h e outra das 14h às 21h no fuso configurado, com pelo menos quatro horas entre reflexões diurnas. Em cada janela o modelo pode ficar em silêncio. Até duas iniciativas espontâneas podem ser criadas por dia, com validade de até 72h.
- Entre 1h e 7h, o Dreaming procura padrões em falas de dias diferentes. Considera até 14 trechos dos últimos 21 dias do canal, sem repetir uma consolidação bem-sucedida com a mesma amostra. Hipóteses ficam no SQLite do plugin por até sete dias de operação. Não são escritas no perfil ou no provedor de memória. A consolidação não envia mensagens.
- O limite budgets.max_reflections_per_day é 3 por padrão, incluindo a consolidação e tentativas que falham. Zero desliga as reflexões. O agendamento não exige chamada a cada minuto. Revisões e investigações posteriores consomem os orçamentos existentes. As investigações espontâneas usam até cinco passos (até quatro consultas e uma conclusão) com web_search, session_search, fact_store e memory, quando disponíveis, e exigem retorno de leitura para comunicar novidades. Uma busca pública pode enviar termos ao provedor de busca.
- A seleção de contexto usa os trechos de conversa, temas em acompanhamento e a ponte de memória. O filtro de dados sensíveis reduz exposição, sem garantia de remoção de todo dado pessoal. Para consultar ou encerrar uma intenção use /living loops e /living resolve ID.

## Comunicação adaptativa

No canal privado fixado, use `/living perfil` para consultar o perfil. Escolha um ajuste por vez com `/living perfil informal`, por exemplo. O tom pode ser natural, informal ou formal. O detalhe pode ser curto, detalhado ou auto. O ritmo leve limita a uma iniciativa espontânea por dia. O normal admite até duas, com intervalo mínimo de quatro horas entre envios. Os tetos são `budgets.max_spontaneous_per_day` e `budgets.max_curiosity_steps`, respeitando o limite global da investigação.

Use `/living feedback` para ver avisos das últimas 24 horas e `/living feedback util|menos|curto|detalhes ID` para avaliar ou corrigir. O ID é opcional quando há só um aviso. A primeira resposta em até 30 minutos pode sinalizar interesse pelo assunto ou uma preferência explícita. Duas reações de vantagem entre as dez últimas ajustam o detalhe automático. Três iniciativas da última semana sem reação após 24 horas reduzem o ritmo se não houver reação mais recente. A preferência de horário orienta o modelo após três respostas no mesmo período com maioria absoluta.

O SQLite local guarda tema filtrado, horários, categoria e reação dos avisos comuns aceitos pelo gateway. Aceitação não comprova leitura. O perfil considera 30 dias e limpa registros antigos na próxima gravação. Use `/living perfil off` para suspender coleta e inferência, `on` para retomar ou `reset` para apagar esse histórico e restaurar preferências. O planejador pode interpretar a primeira resposta na mesma inferência que decide as retomadas. Ele recebe o ID e o tema filtrado de até quatro avisos elegíveis por fala. Avaliações manuais prevalecem. Sem planejador ou com orçamento configurado em zero, a interpretação usa regras locais.

## Continuidade de objetivos

A consolidação noturna pode registrar até três mudanças por rodada, usando a mesma chamada do modelo. Na consolidação, um objetivo novo exige falas do canal privado fixado em duas datas distintas. O modelo pode relacionar falas sem termos em comum citando um trecho literal de cada uma. O plugin confere os trechos antes de aceitar a associação. Se a resposta omitir esses trechos, a validação antiga por palavras ainda se aplica. Uma fala mais recente pode atualizar o progresso ou indicar encerramento. O SQLite mantém até 20 registros por canal, incluindo encerrados, com o resumo anterior, o atual e uma referência à conversa. O prazo é de 90 dias desde a última evidência, com limpeza nos ciclos de reflexão. As hipóteses curtas continuam separadas. Não há gravação no Holographic.

O planejador também pode iniciar um objetivo a partir de uma única fala sobre uma [fonte autorizada](monitoramento.md#objetivos-e-fontes-públicas).

Use `/living objetivos` para listar os ativos e `/living objetivos encerrar ID` para interromper retomadas espontâneas relacionadas. Uma iniciativa vinculada ao ID do objetivo é bloqueada se ele for encerrado ou expirar. Para iniciativas antigas sem ID, a proteção local usa o título normalizado. Lembretes independentes continuam ativos. Os objetivos orientam as reflexões existentes sem aumentar a frequência de envio.

Nas iniciativas espontâneas, o modelo compara a oportunidade com trechos de respostas anteriores. A revisão e a investigação recuperam as conversas citadas do mesmo canal. O plugin descarta repetições detectadas antes de encaminhar a mensagem. No gateway, a instrução explica que o usuário não viu o gatilho e pede uma abertura que situe o assunto. Esses filtros reduzem repetições, mas não garantem a redação final do modelo.

## Como o modelo decide

- Na triagem, o modelo pode selecionar uma das pendências apresentadas ou manter assuntos independentes. Para conversas, o plugin completa a seleção com itens recentes do mesmo canal, até cinco no total. Uma referência fora da lista não autoriza a alteração de uma pendência.
- Na varredura da memória, o modelo pode sugerir quando vale a pena voltar ao assunto. O plugin verifica o fuso, o prazo e o limite de 90 dias. Sem uma data válida, distribui as consultas iniciais com cinco minutos entre elas.
- Em uma reflexão, o modelo pode distinguir assuntos parecidos explicando a diferença e identificando os trechos de origem. Silenciamentos, objetivos encerrados e duplicações exatas em aberto continuam bloqueados.
- Na investigação, um trecho novo de uma busca pública, também presente na mensagem, permite rever o filtro de semelhança. A comparação literal verifica que o trecho ocorreu na busca. A interpretação do conteúdo continua sujeita a erro.

Essas decisões usam as chamadas existentes. Contextos e respostas mais longos podem aumentar o uso de tokens. Consulte [os cenários de teste](../tests/test_semantic_review.py).
