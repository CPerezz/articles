#!/bin/sh
# Address reuse among contracts that are created and destroyed in one transaction (whole window, 2025-12-17 to
# 2026-12-17): per init code hash, how many addresses are created more than once, and how often.
W="meta_network_name='mainnet' AND block_number BETWEEN 24031780 AND 26649505"
panda clickhouse query-raw clickhouse-raw "
WITH cr AS (SELECT DISTINCT block_number, transaction_hash, contract_address, init_code_hash, factory FROM canonical_execution_contracts WHERE $W),
per AS (SELECT contract_address, any(init_code_hash) ich, any(factory) factory, count() n_create, min(block_number) b0, max(block_number) b1 FROM cr GROUP BY contract_address HAVING n_create > 1)
SELECT ich, factory, count() n_addr, sum(n_create) n_creations, max(n_create) max_per_addr, quantileExact(0.5)(n_create) med_per_addr,
  quantileExact(0.5)(intDiv(b1-b0, n_create-1)) med_blocks_between, any(contract_address) example
FROM per GROUP BY ich, factory ORDER BY n_creations DESC" > reuse_by_ich.json
echo "rows $(jq '.rows|length' reuse_by_ich.json)"
