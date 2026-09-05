# Migrações e rollback

As migrações são somente incrementais e registradas em `schema_version`. Antes de
atualizar uma base com dados, faça uma cópia SQLite consistente:

```powershell
Copy-Item data/synditracker.db data/backup/synditracker-AAAAmmdd-HHmmss.db
synditracker init
```

Para voltar a uma versão anterior da aplicação, restaure a cópia correspondente e rode
a versão de código que a criou. Não há rollback automático e nenhum procedimento deve
recalcular ou sobrescrever eventos históricos; uma nova classificação é uma nova saída
com sua própria proveniência.

Confira antes e depois com `synditracker baseline`. O relatório contém apenas versões,
hash do schema e contagens — nunca textos, URLs, tokens ou caminhos locais.

## Execuções interrompidas e retry

Cada estágio atualiza um heartbeat enquanto avança. Ao abrir a aplicação, uma `run`
ou varredura que permaneceu `rodando` além de `SYNDITRACKER_EXECUCAO_TTL_SEGUNDOS`
(padrão: 3600 s) é marcada como `interrompida`, mantendo o último estágio conhecido.

Rode novamente o mesmo estágio para continuar. Uma nova linha em `run` será criada com
`retry_de_run_id` apontando para a tentativa interrompida; a antiga nunca é reaberta.
As filas selecionam somente itens ainda pendentes, e o finalizador recalcula os totais
a partir das tabelas de fatos, então repetir não soma métricas nem duplica contagens.

Para reconciliar manualmente uma varredura depois de uma intervenção:

```powershell
synditracker process --stage finalize --varredura-id ID
```
