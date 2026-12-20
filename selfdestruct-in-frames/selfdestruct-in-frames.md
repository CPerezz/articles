# Who still needs SELFDESTRUCT? A year of mainnet, and what frame transactions should do with it

*Every SELFDESTRUCT of the last year, what it was for, and what each rule proposed for EIP-8141 frame transactions would do to it.*

On December 17, [EIP-8141](https://eips.ethereum.org/EIPS/eip-8141) gained a rule: in a frame transaction, SELFDESTRUCT reverts ([ethereum/EIPs#12946](https://github.com/ethereum/EIPs/pull/12946)). It closes a replay bug that Paweł Bylica found, and it was merged "pending a smart contract analysis to make sure it doesn't break existing contracts". This post is my attempt at that analysis: every SELFDESTRUCT executed on mainnet between December 17, 2025 and December 17, 2026, what it was for, and what each rule on the table would do to it.

How often it's used is only half the question. If SELFDESTRUCT only saves an MEV bot some gas, losing it doesn't matter. What matters is whether taking it out of frame transactions makes something impossible, and whether whoever relies on it has a way out.

> **The short version.** Banning SELFDESTRUCT from frame transactions breaks nobody who needs it today. 0.265 % of transactions use it, 54 senders send 94.6 % of those, and all of them can keep sending the transaction types they use now. Builders don't need it either. What a ban takes away is small: re-creating deposit addresses, releasing old ENS deeds, and pushing ETH to the 0.18 % of recipients that refuse a call. **The real choice is between two rules that both close the replay: a revert, which lets a frame transaction make SELFDESTRUCT fail inside contracts that don't expect it, and SENDALL, which lets a frame transaction leave behind an account that can never be created again.** I'd pick SENDALL; [the last section](#where-i-land) says why.

## The bug: one transaction, many inclusions

![Figure 1: a sponsored frame transaction that deploys its own sender and self-destructs it. EIP-6780 deletes the sender at the end of the transaction, its nonce is zero again, and the same transaction is valid again.](figures/f01-replay.svg)

A frame transaction is tied to one inclusion by the sender's nonce, and by nothing else. [EIP-6780](https://eips.ethereum.org/EIPS/eip-6780) still deletes a contract that self-destructs in the transaction that created it, and a frame transaction can create its own sender. Delete the sender and its nonce is zero again. The same transaction, with the same hash, is then valid again, in the same block or a later one, and the payer is charged each time.

I ran Paweł's test ([execution-specs#4166](https://github.com/ethereum/execution-specs/pull/4166)) on the EELS Bogotá branch, and the replay is real. Anyone who gets one transaction sponsored can do it, and a builder can include the copies itself: the public mempool's ban on SELFDESTRUCT only covers the validation frames.

## Five rules close it; one doesn't

![Figure 2: which rules stop the replay, route by route. Every cell is an EELS run.](figures/f02-closure.svg)

The rule that reverts is [execution-specs#4199](https://github.com/ethereum/execution-specs/pull/4199); for the others I wrote local patches from the PR texts. Two things stand out.

- Applying EIP-6780 per frame ([#12898](https://github.com/ethereum/EIPs/pull/12898)) leaves the collision route open ([#12951](https://github.com/ethereum/EIPs/pull/12951)). An account that self-destructs in the frame that created it is still deleted, so the replay survives if one frame can do three things: create the sender, approve payment (which increments the sender's nonce) and self-destruct the sender. That takes a sender that approved execution before it had code, which only a plain key can do. So its address must be both a key's address and a CREATE2 address: a collision, about 2^80 work to find, once. [#12907](https://github.com/ethereum/EIPs/pull/12907) closes the route by allowing approval only in VERIFY frames. Those can't create or delete accounts, so no frame can do all three.
- Per-frame EIP-6780 closes the deploy-frame and constructor routes only if deletions really happen when each frame ends. My first patch only reset "created in this frame" at each frame; it left both routes open.

So the replay alone doesn't pick a rule. What separates the rules is what they do to the contracts people use today.

## A year of SELFDESTRUCT

![Figure 3: SELFDESTRUCT transactions per month, by use. The jump in August is a payment forwarder that block builders adopted.](figures/f03-year.svg)

5,471,675 executions in 2,057,941 transactions: 0.265 % of the year's transactions, sent by 8,265 of about 95 million senders. Until August it was 0.03 % to 0.08 % of transactions a month. Then block builders started paying proposers through a 20-byte contract that self-destructs, and that one use is now three quarters of the transactions.

![Figure 4: the same year by four measures. Each use leads on a different one.](figures/f04-who.svg)

Each measure has a different leader. Most executions are XEN Torrent's, because one claim calls hundreds of old proxies. Most transactions are builders'. Most senders deploy a one-shot contract that dies in its own transaction. Most ETH is builders' again. And usage is concentrated: 54 senders sent 94.6 % of the transactions, and 7,312 of the 8,265 sent ten or fewer.

## What it's for

![Figure 5: what each use gets from SELFDESTRUCT, and what else could give it.](figures/f05-purposes.svg)

I grouped every execution by what it does, and read the code behind the largest groups. Most uses have another way to do the same job, usually a plain value CALL. One has no reason left at all: since EIP-6780, the SELFDESTRUCT in an XEN Torrent claim moves nothing and deletes nothing. It only has to not fail.

Three things have no substitute today:

- **Re-creating a deposit address.** Payment processors give each customer a CREATE2 address. A sweep creates a forwarder there, sends the funds to the operator and self-destructs, so the same address can be created again for the next deposit. In the year, 98,885 sweeps re-created an address used before, at 34,379 addresses. For new addresses, a forwarder that stays, or [TCREATE](https://eips.ethereum.org/EIPS/eip-8360), does the same job. For addresses already handed out, no other code can ever run there.
- **Releasing an old ENS deed.** 133,176 deeds of the 2017 registrar still hold 8,974 ETH. The only way to get it back ends in SELFDESTRUCT, in code nobody can change.
- **Paying a recipient that refuses a call.** Bridges and libraries keep a SELFDESTRUCT push as a fallback for that. It's what SENDALL would keep, and it covers 0.18 % of the ETH that SELFDESTRUCT delivered (Figure 7).

## The builders

![Figure 6: the builders' payment forwarder, why a relay wrote it, and whether its recipients would accept a plain CALL.](figures/f06-builders.svg)

The builders' contract comes from Gattaca's relay ([helix#466](https://github.com/gattaca-com/helix/pull/466)). It does two things. It binds the payment to one slot, so a payment that leaks or gets reorged can't pay twice (that check has fired 108 times since August). And it pays without running the recipient's code. It doesn't save gas: a payment costs 29,022 gas against 21,000 for a transfer.

Could builders pay another way? Of the 38,735 fee recipients of the year, 7 refuse a value CALL, and one of those is the beacon deposit contract, set as fee recipient for 13 blocks. Builders also send these payments as ordinary transactions, which none of these rules touch. After Glamsterdam, ePBS pays a bid from the builder's staked balance on the consensus layer ([EIP-7732](https://eips.ethereum.org/EIPS/eip-7732)), with no EVM code involved. No rule for frame transactions stops a builder from paying a proposer.

## Could a call have done it?

![Figure 7: every SELFDESTRUCT payment of the year, replayed as a value CALL from the same contract at the block before, and every proposer fee recipient tested the same way.](figures/f07-payability.svg)

Leaving out flash-loan round trips, a CALL would have failed for 1,657 of 1,801,039 payments: 131.7 ETH out of 74,278. A quarter of the ETH went to contracts that need more than the 2,300 gas of a `transfer()`, and a CALL with more gas pays them.

## What each rule does to real transactions

![Figure 8: real transactions re-executed with the opcode changed, by use.](figures/f08-replayed.svg)

I re-executed 690 real transactions on their own pre-state with the opcode changed. Run unchanged, every one reproduced its real receipt and state diff. Under the revert, every sampled transaction fails as a whole: nothing changes beyond the fee, and the sender can send it again as an older transaction type. Under SENDALL, contracts that already existed behave exactly as today, and they are 89.8 % of all executions. A contract created in the same transaction stays behind instead of being deleted.

Neither rule touches anyone who keeps today's transaction types. What matters is what happens once senders move to frames, and for an account that has retired its ECDSA key ([EIP-7851](https://eips.ethereum.org/EIPS/eip-7851)), frames are the only type left.

## Paweł's concern: a revert that the caller survives

![Figure 9: the replays where a caller survived the revert, and the transaction succeeded with a different effect.](figures/f09-survived-revert.svg)

Paweł's [objection](https://github.com/ethereum/EIPs/pull/12946) is that the revert lets a frame transaction make SELFDESTRUCT fail inside existing contracts. A caller that ignores the failure carries on and does something its author never meant. The replays found this 10 times in 690, in three shapes. None of them benefits the sender, and none is in the random sample.

A stronger case is in a library. Solady's `forceSafeTransferETH` pays with a CALL, and if the recipient refuses, it pushes the ETH through a contract that self-destructs. In some older versions, when that push fails, the function can return without paying and without reverting. Later versions revert. Under the revert rule the push always fails in a frame transaction, so a contract built with those versions would record a payment it never made. The replays can't show this, because it has never happened.

## SENDALL's problem: addresses that can't come back

![Figure 10: a reused deposit address under today's rules, the revert, SENDALL, and EIP-4758 in every transaction.](figures/f10-deposit-address.svg)

SENDALL never deletes, so a contract created and destroyed in the same frame transaction stays. It keeps nonce 1, and no code in 99.1 % of cases. An address with a nonce can never be created again ([EIP-684](https://eips.ethereum.org/EIPS/eip-684)), so for a deposit sweeper that address is finished. In simulation, 52 of 56 operators' next sweep reverts, and anything the customer sends to the address afterwards is stuck there for good.

An operator avoids this by sweeping with an older transaction type. The catch is that 15 of the 56 let anyone start a sweep, so under SENDALL a stranger could finish off a customer's deposit address on purpose. Those 15 account for 8.1 % of the re-creations, and none of the large operators is among them. It's also the one breakage [EIP-4758](https://eips.ethereum.org/EIPS/eip-4758) announced in 2022: "The only use that breaks is where a contract is re-created at the same address using `CREATE2`".

## Create-and-destroy gets expensive anyway

![Figure 11: gas for two create-and-destroy patterns today, under Glamsterdam's state gas, with a refill, and with the designs that replace them.](figures/f11-gas.svg)

Glamsterdam changes the economics before Hegotá does. Its state gas ([EIP-8037](https://eips.ethereum.org/EIPS/eip-8037)) charges a contract created in a transaction as though it stays, even if it self-destructs. From January 26, 2027 the sampled USDT sweep costs 263,982 gas instead of 97,919, in every transaction type, unless [#12892](https://github.com/ethereum/EIPs/pull/12892)'s refill lands. A forwarder that stays costs about 64,000. Operators get a reason to drop create-and-destroy that has nothing to do with frames.

## The scorecard

![Figure 12: what each rule does to each use, sent in a frame transaction, and whether it closes the replay.](figures/f12-scorecard.svg)

Read it column by column. In a frame transaction, the revert is the only rule that changes how existing contracts behave, and SENDALL is the only one that leaves state behind. Per-frame EIP-6780 with #12907, and never deleting the sender (soispoke's suggestion), both close the replay and change nothing I could observe. Both were turned down because they keep deletion, or a special case, in a new transaction type.

## Where I land

Banning SELFDESTRUCT from frame transactions is safe as far as this data goes: nobody needs to send it from a frame today, builders included. If the choice were between the ban and nothing, I'd keep the ban.

But the ban isn't the only option, and I'd make SELFDESTRUCT a SENDALL in frame transactions, for three reasons:

1. **Frames are where everyone ends up.** An account that retires its ECDSA key can only send frame transactions, so whatever SELFDESTRUCT does in frames is what it will do for every migrated account. The destination named so far is EIP-4758 (SENDALL in every transaction), which ACDE keeps as the fallback, and #12946 calls itself a first step towards it. A ban in frames overshoots that: an account that has moved could never again release an old deed itself, or push ETH to a recipient that refuses a call.
2. **It gives frame senders no lever over existing code.** 89.8 % of executions run in contracts that already exist, and for those SENDALL is exactly today's behaviour. The revert changes every one of them, and a popular library shows the kind of code that then breaks quietly.
3. **Its hazard can be listed.** SENDALL breaks re-creation, which EIP-4758 already gave up, and the factories it exposes are in the traces today: 130 re-create addresses, and 15 let anyone sweep. They can be told before the fork.

The revert is still a defensible choice. It's the stricter rule: relaxing it to SENDALL later breaks nothing, while the opposite would. It leaves no accounts behind, and nobody can use it to burn a deposit address. If it stays, two things should go with it: a note in the EIP that callers which tolerate a failed SELFDESTRUCT (like those Solady versions) behave differently in frame transactions, and a migration notice telling deed holders and anyone who relies on a force-send to act before retiring their keys.

What would change my mind: factories that re-create addresses moving to frames, large token flows through the ones anyone can sweep, or a decision that the destination is a full ban rather than EIP-4758.

What this data can't tell: who will send frame transactions (none exist yet), and the intent behind uses whose code isn't verified. The replays change the opcode only: they use legacy transactions as stand-ins for frames, without ORIGIN's new meaning or the frame gas model.

*Written against EIP-8141 at ethereum/EIPs `c97a3d15` (December 17, 2026), EELS `forks/bogota` at `125048f8` and execution-specs#4199 at `953d0558`. Mainnet blocks 24,031,780 to 26,649,505, read from ethPandaOps' Xatu tables and checked against an archive node: no difference in 9,454 traced blocks. Data, queries and scripts are in [this post's data folder](https://github.com/CPerezz/articles/tree/main/selfdestruct-in-frames/data).*
