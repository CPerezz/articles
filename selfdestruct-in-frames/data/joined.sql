WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_from, action_to, action_value FROM canonical_execution_traces WHERE meta_network_name='mainnet' AND block_number BETWEEN 24031780 AND 26649505 AND action_type='suicide'),
c AS (SELECT DISTINCT transaction_hash, result_address FROM canonical_execution_traces WHERE meta_network_name='mainnet' AND block_number BETWEEN 24031780 AND 26649505 AND action_type='create' AND result_address IS NOT NULL AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
tx AS (SELECT DISTINCT transaction_hash, from_address, ifNull(to_address,'') to_address, success, transaction_type FROM canonical_execution_transaction WHERE meta_network_name='mainnet' AND block_number BETWEEN 24031780 AND 26649505 AND transaction_hash GLOBAL IN (SELECT transaction_hash FROM s)),
b AS (SELECT DISTINCT block_number, lower(ifNull(author,'')) author, toDate(block_date_time) d FROM canonical_execution_block WHERE meta_network_name='mainnet' AND block_number BETWEEN 24031780 AND 26649505),
j AS (SELECT s.block_number block_number, b.d d, s.transaction_hash transaction_hash, s.action_from sd_contract, s.action_to benef, s.action_value v,
  (c.result_address != '') created_same_tx, tx.from_address sender, tx.to_address entry, tx.success ok,
  multiIf(startsWith(s.action_from,'0xfeeeeee') OR lower(tx.from_address)=b.author, '1 builder payment',
          tx.to_address='0x0a252663dbcc0b073063d6420a40319e438cfa59', '2 XEN Torrent proxies',
          (c.result_address != '') AND tx.to_address='', '3 ephemeral: deploy tx',
          (c.result_address != ''), '4 ephemeral: via contract call',
          '5 existing contract, other') fam
FROM s GLOBAL LEFT JOIN c ON s.transaction_hash=c.transaction_hash AND s.action_from=c.result_address
GLOBAL LEFT JOIN tx ON s.transaction_hash=tx.transaction_hash
GLOBAL LEFT JOIN b ON s.block_number=b.block_number)
