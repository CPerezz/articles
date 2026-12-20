#!/bin/sh
# A deterministic random sample of SELFDESTRUCT transactions per family (joined.sql's families), drawn by the
# hash of the transaction hash: family 1 1/20000, 2 1/500, 3 1/1000, 4 1/4000, 5 1/250. One query per quarter.
for r in "24031780 24680000" "24680001 25340000" "25340001 26000000" "26000001 26649505"; do set -- $r
W="meta_network_name='mainnet' AND block_number BETWEEN $1 AND $2"
panda clickhouse query-raw clickhouse-raw "
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from, action_to, action_value FROM canonical_execution_traces WHERE $W AND action_type='suicide'),
c AS (SELECT DISTINCT transaction_hash, result_address FROM canonical_execution_traces WHERE $W AND action_type='create' AND result_address IS NOT NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address FROM canonical_execution_transaction WHERE $W AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author FROM canonical_execution_block WHERE $W),
j AS (SELECT s.transaction_hash h, s.block_number bn, multiIf(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, 1,
          tx.to_address='0x0a252663dbcc0b073063d6420a40319e438cfa59', 2, ifNull(c.result_address,'')!='' AND tx.to_address='', 3, ifNull(c.result_address,'')!='', 4, 5) fam
      FROM s GLOBAL LEFT JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
      GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash GLOBAL LEFT JOIN b ON s.block_number=b.block_number)
SELECT h, min(fam) fam, any(bn) bn FROM j GROUP BY h
HAVING (fam=1 AND cityHash64(h)%20000=7) OR (fam=2 AND cityHash64(h)%500=7) OR (fam=3 AND cityHash64(h)%1000=7) OR (fam=4 AND cityHash64(h)%4000=7) OR (fam=5 AND cityHash64(h)%250=7)" > sample_$1.json &
done
wait
