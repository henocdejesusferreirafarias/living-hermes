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

Com essa receita, o próximo ciclo elegível consulta a caixa após cinco minutos. A primeira leitura pode trazer mensagens antigas. Se o mesmo ID reaparecer, o monitor o descarta mesmo que o assunto tenha mudado. O campo `after` só funciona se a ferramenta interpretar corretamente o valor do cursor.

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

## Diagnóstico

Comece por `/living probes`. O estado descreve a receita, sem comprovar que cada evento chegou ao destino.

| Estado | O que verificar |
| --- | --- |
| `active` | O monitor está habilitado. Confira o intervalo, a resposta da fonte e as filas em `/living queues`. |
| `paused_missing_tool` | A ferramenta desapareceu do catálogo. O monitor pode voltar quando ela reaparecer. |
| `paused_auth_error` | Verifique a autorização na integração de origem. A volta da ferramenta ao catálogo não reativa automaticamente esse estado. |
| `healing` | A receita entrou em reparo. Se persistir, confira se houve interrupção durante a recompilação. |
| `disabled_error` | O monitor esgotou as tentativas de reparo. Revise o formato da resposta e os parâmetros da ferramenta. |

Se a ferramenta estiver disponível e ainda não existir receita, `hermes living setup` força nova seleção de candidatas. O comando executa um ciclo no modo atual. Receitas já cadastradas ficam fora da seleção inicial, inclusive as pausadas.

## Limites atuais

- **Itens editáveis.** A chave de deduplicação combina monitor e ID. Isso funciona bem para mensagens novas. Alterações de horário, cancelamentos e reaberturas precisam de uma versão ou comparação dos campos relevantes para gerar outro sinal com o mesmo ID.
- **Cobertura.** O catálogo é salvo antes da compilação. O agendador tenta até 12 candidatas por ciclo. Ferramentas que ficaram fora desse lote ou falharam na primeira compilação podem depender de uma nova varredura forçada.
- **Mudanças de contrato.** Alterar os parâmetros de uma ferramenta muda a assinatura do catálogo. Uma receita existente com o mesmo nome continua em uso sem revalidação imediata. Uma lista vazia passa na validação inicial sem testar o mapeamento dos campos.
- **Frequência.** O agendador chama a varredura em cada ciclo. O campo `capability_scan_interval_seconds` é aceito pela configuração, mas ainda não limita essa chamada. Os intervalos individuais das receitas são respeitados.
- **Cursores.** A estratégia por data compara texto. Formatos ou fusos diferentes podem quebrar a ordenação. Cada execução lê uma resposta por monitor, sem percorrer automaticamente todas as páginas.

Veja os [testes de receitas](../tests/test_probes.py) e os [testes de descoberta](../tests/test_capability_watcher.py).
