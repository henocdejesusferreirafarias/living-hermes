# Monitoramento por receitas

[Voltar ao README](../README.md) · [Operação](operacao.md)

Um **probe** é um monitor persistente. Uma **receita** descreve como consultar uma ferramenta e transformar a resposta em sinais. O modelo ajuda a interpretar a interface da ferramenta. O Python repete a consulta conforme o intervalo definido na receita.

## Exemplo de uma receita

Exemplo ilustrativo para uma ferramenta que devolve uma lista em `messages`. Os nomes e campos precisam corresponder ao conector instalado.

```json
{
  "probe_id": "caixa-de-entrada",
  "tool_name": "mail_list_messages",
  "source_kind": "email",
  "args_template": {"after": "{{cursor}}", "limit": 20},
  "items_path": "messages",
  "field_map": {"id": "id", "title": "subject", "body": "snippet", "timestamp": "date"},
  "cursor_strategy": "timestamp",
  "poll_interval_seconds": 300
}
```

Com essa receita, o próximo ciclo elegível consulta a caixa após cinco minutos. A primeira leitura pode trazer mensagens antigas. Se o mesmo ID reaparecer com o assunto alterado, o monitor registra uma nova versão. O campo `after` só funciona se a ferramenta interpretar corretamente o valor do cursor.

## Onde o modelo participa

| Etapa | Implementação | Uso do modelo |
| --- | --- | --- |
| Descoberta | [Watcher](../living_hermes/capability_watcher/watcher.py) compara nomes, conjuntos de ferramentas e parâmetros com a última varredura. | Local |
| Seleção | [Selector](../living_hermes/capability_watcher/selector.py) prioriza ferramentas que listam eventos recentes. | Pode consultar o modelo por fonte. Há uma alternativa local. |
| Compilação | [Compiler](../living_hermes/probes/compiler.py) cria e valida a receita com uma chamada real à ferramenta. | Pode gerar, corrigir ou reutilizar uma receita compatível de outra conta Composio. |
| Coleta | [Runner](../living_hermes/probes/runner.py) aplica argumentos, extrai os itens e salva o cursor. | Sem inferência do plugin na consulta normal. |
| Análise | [Scheduler](../living_hermes/scheduler.py) encaminha os sinais para triagem e possível investigação. | Pode consumir Jev e o modelo do Hermes. |
| Reparo | Após três falhas consecutivas, o monitor pode tentar recompilar se o descritor estiver disponível. | Até duas tentativas de reparo registradas por monitor. |

**Privacidade.** A seleção de ferramentas de leitura usa heurísticas. Prefira credenciais com permissões restritas na origem. Se a validação falhar, o compilador pode incluir até 1.200 caracteres da resposta real na nova solicitação ao modelo. Isso também vale em `shadow`.

## Mudanças, recuperação e ritmo

- A primeira leitura de um ID já conhecido antes da atualização cria uma referência silenciosa. Depois disso, o plugin compara título, corpo normalizado, autor, URL, data e campos comuns de calendário e tarefas. Uma reversão também conta como mudança. Exclusões exigem um indicador explícito na resposta. Um item ausente pode ter saído da página consultada.
- O gateway reutiliza o catálogo pelo intervalo configurado, 15 minutos por padrão. Uma mudança nos parâmetros coloca a receita na fila de revalidação. O agendador processa até 12 candidatas por ciclo, mantendo as demais no SQLite. Uma falha adia a tentativa seguinte, de cinco minutos até um dia. A receita anterior aguarda a revalidação. O comando `hermes living setup` força uma varredura e antecipa as tentativas pendentes.
- Uma lista vazia valida apenas a estrutura externa. O monitor só pode comparar itens devolvidos pelo conector. Uma fonte que entrega apenas criações, omite cancelamentos ou pagina os resultados pode esconder mudanças. Cada rodada lê uma resposta por receita.
- Entre 22h e 7h no fuso configurado, o intervalo normal quadruplica. Depois de 24 consultas sem mudanças, dobra. O máximo é um dia. Uma pendência vinculada à fonte com vencimento nas próximas seis horas reduz o intervalo-base pela metade, com piso de um minuto.

## Diagnóstico

Use `/living sensors` na conversa privada fixada ou `hermes living sensors` no terminal. O painel mostra a última consulta bem-sucedida, a próxima tentativa, as mudanças, a fila de compilação e os erros. Uma fonte sem sucesso registrado aparece com um traço. Consulte `/living probes` para ver as ferramentas.

| Estado | Interpretação |
| --- | --- |
| `active` | Receita habilitada. Ainda pode haver falhas temporárias. |
| `atrasado` | Passaram mais de dois ciclos desde a consulta prevista. Confira o gateway e o agendador. |
| `limite da fonte` | A integração indicou excesso de consultas. O plugin espera de dez minutos a duas horas, sem recompilar. |
| `paused_auth_error` | Verifique as permissões de origem. O plugin testa a recuperação a cada hora sem repetir o alerta a cada tentativa. |
| `paused_missing_tool` | Ferramenta ausente. Ao retornar, a receita passa por revalidação. |
| `revalidando` | A receita aguarda uma compilação válida. |
| `healing` ou `disabled_error` | Reparo em andamento ou tentativas esgotadas. Confira a resposta da fonte e os argumentos. |

Os totais dos sensores contam rodadas e sinais gerados em UTC. Uma rodada pode incluir mais de uma requisição. Investigações, envios e uso do modelo abrangem todo o plugin. O total de tokens considera apenas o que o Hermes informou no dia local. A utilidade usa avaliações explícitas dos últimos 30 dias.

## Objetivos e fontes públicas

O catálogo de domínios começa vazio. Use o terminal para controlar quais sites e subdomínios o plugin pode consultar automaticamente.

```bash
hermes living sensors add uema uema.br
hermes living sensors sources
hermes living sensors remove uema
```

O nome curto da fonte deve constar na fala do usuário. No planejamento de conversas ou na consolidação noturna, o modelo pode indicar uma mudança pública a acompanhar. O [validador](../living_hermes/probes/goals.py) aceita de um a cinco termos da própria fala, verifica a autorização e limita a criação ao modo live no canal privado fixado. Não há vocabulário fixo por assunto. Isso permite acompanhar desde versões de software até ingressos. Use `/living objetivos encerrar ID` para encerrar um acompanhamento.

1. Com perfil privado fixado, reflexões e planejamento ativos, o plugin seleciona até cinco objetivos elegíveis e processa um por ciclo. A descoberta usa `web_search` com domínio e termos selecionados. O filtro de dados pessoais é parcial. O provedor de busca pode cobrar pela consulta.
2. O plugin testa até duas páginas por tentativa. Lê HTML público por HTTPS com certificado válido, sem cookies, redirecionamentos, parâmetros de consulta ou execução de JavaScript. O limite é 1 MB. Só considera links do domínio autorizado e subdomínios.
3. A primeira leitura guarda até 500 assinaturas de links e títulos. A leitura normal ocorre a cada quatro horas, sem inferência do plugin. Uma mudança antecipa a próxima para uma hora. Falhas geram espera progressiva e três falhas provocam nova descoberta.
4. Um link novo ou renomeado gera uma intenção de investigação. A revisão pode cancelar ou adiar. A busca precisa retornar o endereço exato para o resultado avançar. A correspondência da URL não garante que o modelo interpretou o conteúdo corretamente. Horários, orçamento e intervalos de envio continuam valendo.

Se nenhum índice puder ser lido, o estado `search` identifica uma alternativa. O monitor compara até dois resultados relevantes do buscador a cada oito horas no domínio autorizado. A primeira amostra é silenciosa. Mudanças de classificação podem gerar candidatos antigos para revisão. O buscador pode consumir cota própria. O estado `search_retry` indica falha ao renovar essa amostra.

O monitor acompanha índices de links. Ele pode perder edições internas de documentos com título e endereço estáveis, páginas dinâmicas ou publicações ainda não indexadas pelo buscador. Desativar as reflexões com `/living mind off` interrompe essa camada. As receitas das integrações continuam funcionando.

[Testes de sensores](../tests/test_sensors.py) · [Testes de receitas](../tests/test_probes.py)
