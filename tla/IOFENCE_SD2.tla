----------------------------- MODULE IOFENCE_SD2 -----------------------------
(***************************************************************************)
(* RV-IOTC v0.2: when is an SD-scoped IO fence enough? Detailed model.     *)
(*                                                                         *)
(* Device path (devices d, e, f): a request reads the SDCL rules as the    *)
(* checker has OBSERVED them and latches its SDID ("classifying"), the    *)
(* SDID becomes visible to the checker's per-SDID tracking ("classified"),*)
(* the request is authorized with the permissions the checker holds       *)
(* ("authorized"), handed to the interconnect ("sent"), then globally     *)
(* ordered (leaves the model). A request without permission is denied.    *)
(* Device f is behind an IOMMU: its address comes from an IOTLB entry,    *)
(* refreshed by an IOMMU invalidation; IOFENCE.C waits for its requests.  *)
(* Hart path (h, of s1): accesses checked with the hart's cached MPT      *)
(* permissions, refreshed by MFENCE.PA, which also orders prior accesses. *)
(*                                                                         *)
(* Software makes ONE change, then runs its fence sequence (one atomic    *)
(* step taken once its completion conditions hold), then relies on it.   *)
(* Safe: once the sequence has completed, no request that uses a right    *)
(* withdrawn by the change is still pending (not yet globally ordered).   *)
(*                                                                         *)
(* IOFENCE_SD(S) variants: completion requires                             *)
(*   OBSERVE : prior SDCL writes and MPT invalidations observed by checker *)
(*   SCOPE   : which requests of S are waited for: "pipeline" (from the   *)
(*             read of the rules), "classified", or "authorized" only      *)
(*   POINT   : "ordered" (globally ordered) or "sent" (handed over)        *)
(*   S       : STRATEGY global, old_only, new_only, changed, single        *)
(* MFENCE / IOMMUF: whether MFENCE.PA / IOMMU invalidation + IOFENCE.C are *)
(* part of the sequence.                                                   *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets
CONSTANTS CHANGE, STRATEGY, SCOPE, POINT, OBSERVE, MFENCE, IOMMUF, MaxId

SDs == {"s1", "s2"}
Dev == {"d", "e", "f"}               \* d moves in "sdcl"; e is of s2; f of s1 behind the IOMMU
VARIABLES cfg_sdcl, obs_sdcl, cfg_perm, obs_perm, hcache, cfg_map, iotlb, reqs, nid, phase
vars == <<cfg_sdcl, obs_sdcl, cfg_perm, obs_perm, hcache, cfg_map, iotlb, reqs, nid, phase>>

Sdcl0 == [x \in Dev |-> IF x = "e" THEN "s2" ELSE "s1"]
Perm0 == [s \in SDs |-> IF CHANGE = "share" \/ s = "s1" THEN {"p", "q"} ELSE {"q"}]
Init == /\ cfg_sdcl = Sdcl0 /\ obs_sdcl = Sdcl0
        /\ cfg_perm = Perm0 /\ obs_perm = Perm0 /\ hcache = Perm0["s1"]
        /\ cfg_map = "p" /\ iotlb = "p" /\ reqs = {} /\ nid = 0 /\ phase = "before"

Add(r) == /\ nid < MaxId /\ nid' = nid + 1 /\ reqs' = reqs \cup {[r EXCEPT !.id = nid]}
Keep == UNCHANGED <<cfg_sdcl, obs_sdcl, cfg_perm, obs_perm, hcache, cfg_map, iotlb, phase>>
Move(r, s) == reqs' = (reqs \ {r}) \cup {[r EXCEPT !.st = s]}

\* ---------------- traffic ----------------
DevReq(x, g) == Add([id |-> 0, src |-> x, sd |-> obs_sdcl[x], pg |-> g, st |-> "classifying"]) /\ Keep
IommuReq == Add([id |-> 0, src |-> "f", sd |-> obs_sdcl["f"], pg |-> iotlb, st |-> "classifying"]) /\ Keep
HartReq(g) == g \in hcache /\ Add([id |-> 0, src |-> "h", sd |-> "s1", pg |-> g, st |-> "sent"]) /\ Keep
Classify(r)  == r \in reqs /\ r.st = "classifying" /\ Move(r, "classified") /\ UNCHANGED nid /\ Keep
Authorize(r) == /\ r \in reqs /\ r.st = "classified" /\ UNCHANGED nid /\ Keep
                /\ IF r.pg \in obs_perm[r.sd] THEN Move(r, "authorized") ELSE reqs' = reqs \ {r}
Send(r)  == r \in reqs /\ r.st = "authorized" /\ Move(r, "sent") /\ UNCHANGED nid /\ Keep
Order(r) == r \in reqs /\ r.st = "sent" /\ reqs' = reqs \ {r} /\ UNCHANGED nid /\ Keep
\* the checker observes SDCL writes and MPT invalidations after an arbitrary delay
ObserveSdcl == obs_sdcl # cfg_sdcl /\ obs_sdcl' = cfg_sdcl
               /\ UNCHANGED <<cfg_sdcl, cfg_perm, obs_perm, hcache, cfg_map, iotlb, reqs, nid, phase>>
ObservePerm == obs_perm # cfg_perm /\ obs_perm' = cfg_perm
               /\ UNCHANGED <<cfg_sdcl, obs_sdcl, cfg_perm, hcache, cfg_map, iotlb, reqs, nid, phase>>

\* ---------------- software: the change ----------------
Change == /\ phase = "before" /\ phase' = "changed"
          /\ UNCHANGED <<reqs, nid, obs_sdcl, obs_perm, hcache, iotlb>>
          /\ CASE CHANGE \in {"mpt", "hartmpt"} ->
                    cfg_perm' = [cfg_perm EXCEPT !["s1"] = @ \ {"p"}] /\ UNCHANGED <<cfg_sdcl, cfg_map>>
               [] CHANGE = "share" ->
                    cfg_perm' = [s \in SDs |-> cfg_perm[s] \ {"p"}] /\ UNCHANGED <<cfg_sdcl, cfg_map>>
               [] CHANGE = "sdcl" ->
                    cfg_sdcl' = [cfg_sdcl EXCEPT !["d"] = "s2"] /\ UNCHANGED <<cfg_perm, cfg_map>>
               [] CHANGE = "remap" ->
                    cfg_map' = "q" /\ UNCHANGED <<cfg_sdcl, cfg_perm>>

Losing == IF CHANGE = "share" THEN {"s1", "s2"} ELSE {"s1"}     \* SDIDs that lose a right (old SDIDs)
FenceSet == CASE STRATEGY = "global"   -> SDs
              [] STRATEGY = "old_only" -> Losing
              [] STRATEGY = "new_only" -> (IF CHANGE = "sdcl" THEN {"s2"} ELSE Losing)
              [] STRATEGY = "changed"  -> (IF CHANGE = "sdcl" THEN {"s1", "s2"} ELSE Losing)
              [] STRATEGY = "single"   -> {"s1"}
Pending == (CASE SCOPE = "pipeline"   -> {"classifying", "classified", "authorized"}
              [] SCOPE = "classified" -> {"classified", "authorized"}
              [] SCOPE = "authorized" -> {"authorized"})
           \cup (IF POINT = "ordered" THEN {"sent"} ELSE {})
Fence == /\ phase = "changed"
         /\ OBSERVE => (obs_sdcl = cfg_sdcl /\ obs_perm = cfg_perm)
         /\ \A r \in reqs : (r.src \in Dev /\ r.sd \in FenceSet) => r.st \notin Pending
         /\ MFENCE => \A r \in reqs : r.src = "h" => r.st # "sent"
         /\ IOMMUF => \A r \in reqs : r.src # "f"
         /\ hcache' = (IF MFENCE THEN cfg_perm["s1"] ELSE hcache)
         /\ iotlb' = (IF IOMMUF THEN cfg_map ELSE iotlb)
         /\ phase' = "fenced"
         /\ UNCHANGED <<cfg_sdcl, obs_sdcl, cfg_perm, obs_perm, cfg_map, reqs, nid>>

Next == \/ \E x \in {"d", "e"}, g \in {"p", "q"} : DevReq(x, g)
        \/ IommuReq \/ \E g \in {"p", "q"} : HartReq(g)
        \/ \E r \in reqs : Classify(r) \/ Authorize(r) \/ Send(r) \/ Order(r)
        \/ ObserveSdcl \/ ObservePerm \/ Change \/ Fence
Spec == Init /\ [][Next]_vars

\* a pending request (not yet globally ordered) that uses a right withdrawn by the change
Stale(r) ==
    CASE CHANGE \in {"mpt", "share", "hartmpt"} ->
              \/ (r.src \in Dev /\ r.sd \in Losing /\ r.pg = "p" /\ r.st \in {"authorized", "sent"})
              \/ (CHANGE = "hartmpt" /\ r.src = "h" /\ r.pg = "p")
      [] CHANGE = "sdcl"  -> r.src = "d" /\ r.sd = "s1"
      [] CHANGE = "remap" -> r.src = "f" /\ r.pg = "p"
Safe == phase = "fenced" => ~(\E r \in reqs : Stale(r))
\* non-vacuity witness: must be VIOLATED (the fence sequence can complete)
NeverFenced == phase # "fenced"
=============================================================================
