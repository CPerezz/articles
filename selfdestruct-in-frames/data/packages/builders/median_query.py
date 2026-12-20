"""Build the per-beneficiary median-payment SQL for one address chunk (stdin, one address per line)."""
import sys

addrs = [l.strip() for l in sys.stdin if l.strip()]
in_list = ",".join(f"'{a}'" for a in addrs)
print(f"""
WITH s AS (SELECT DISTINCT block_number, transaction_hash, internal_index, action_to AS benef, action_value AS v
  FROM canonical_execution_traces WHERE meta_network_name='mainnet' AND block_number BETWEEN 25682193 AND 26649505
  AND action_type='suicide'
  AND action_from IN ('0xfeeeeee44046c3f61a8cc081e0918ef0de0a7ffc','0xfeeeeee0e9c10f0484111144ba82788e0b550d91','0xfeeeeeeaea9b3ce71ce8a252aaa11d2dc439cc69')
  AND action_to IN ({in_list}))
SELECT benef, quantileExact(0.5)(v) median_v FROM s GROUP BY benef""")
