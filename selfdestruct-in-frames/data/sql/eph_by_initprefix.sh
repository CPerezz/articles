#!/bin/sh
# Contracts created and destroyed in the same transaction, grouped by the first 200 bytes of their init code
# (constructor arguments sit at the end, so the prefix identifies the program), one query per quarter.
for r in "24031780 24680000" "24680001 25340000" "25340001 26000000" "26000001 26649505"; do set -- $r
W="meta_network_name='mainnet' AND block_number BETWEEN $1 AND $2"
panda clickhouse query-raw clickhouse-raw "
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from, action_to, action_value FROM canonical_execution_traces WHERE $W AND action_type='suicide'),
c AS (SELECT transaction_hash, result_address, any(action_from) creator, any(substring(ifNull(action_init,''),1,402)) ip FROM canonical_execution_traces WHERE $W AND action_type='create' AND result_address IS NOT NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s) GROUP BY transaction_hash, result_address),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address FROM canonical_execution_transaction WHERE $W AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s))
SELECT if(tx.to_address='', '3', '4') fam, toString(cityHash64(c.ip)) iph, any(c.ip) init_prefix, count() n_sd, uniqExact(s.transaction_hash) n_tx,
  groupUniqArray(20000)(tx.from_address) senders, groupUniqArray(200)(tx.to_address) entries, groupUniqArray(200)(c.creator) creators,
  uniqExact(s.action_from) n_contracts, groupUniqArray(200)(s.action_to) benefs, uniqExact(s.action_to) n_benef, toString(sum(s.action_value)) wei,
  countIf(s.action_value>0) n_val, any(s.transaction_hash) ex_tx, min(s.block_number) b_first, max(s.block_number) b_last
FROM s GLOBAL INNER JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
GROUP BY fam, iph" > eph_ip_$1.json &
done
wait
