#!/bin/sh
# Families 1, 2 and 5 (SELFDESTRUCT in a contract that existed before the transaction), grouped by the
# self-destructing contract and the transaction's entry point, one query per quarter of the window.
for r in "24031780 24680000" "24680001 25340000" "25340001 26000000" "26000001 26649505"; do set -- $r
W="meta_network_name='mainnet' AND block_number BETWEEN $1 AND $2"
panda clickhouse query-raw clickhouse-raw "
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from, action_to, action_value, ifNull(trace_address,'') ta FROM canonical_execution_traces WHERE $W AND action_type='suicide'),
c AS (SELECT DISTINCT transaction_hash, result_address FROM canonical_execution_traces WHERE $W AND action_type='create' AND result_address IS NOT NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address FROM canonical_execution_transaction WHERE $W AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author FROM canonical_execution_block WHERE $W)
SELECT multiIf(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, '1', tx.to_address='0x0a252663dbcc0b073063d6420a40319e438cfa59', '2', '5') fam,
  if(fam='2', '', s.action_from) sd, tx.to_address entry, count() n_sd, uniqExact(s.transaction_hash) n_tx,
  groupUniqArray(20000)(tx.from_address) senders, uniqExact(s.action_from) n_contracts, groupUniqArray(50)(s.action_to) benefs,
  uniqExact(s.action_to) n_benef, toString(sum(s.action_value)) wei, countIf(s.action_value>0) n_val, any(s.transaction_hash) ex_tx,
  min(if(s.ta='',0,length(splitByChar(',',s.ta)))) mindepth, max(if(s.ta='',0,length(splitByChar(',',s.ta)))) maxdepth,
  min(s.block_number) b_first, max(s.block_number) b_last
FROM s GLOBAL LEFT JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
GLOBAL LEFT JOIN b ON s.block_number=b.block_number
WHERE ifNull(c.result_address,'') = ''
GROUP BY fam, sd, entry" > fam15_$1.json &
done
wait
