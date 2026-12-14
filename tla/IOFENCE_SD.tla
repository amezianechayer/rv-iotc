----------------------------- MODULE IOFENCE_SD -----------------------------
(***************************************************************************)
(* RV-IOTC v0.1: when is an SD-scoped fence enough?                        *)
(*                                                                         *)
(* A checker classifies each device request under the SDID given by its    *)
(* SDCL rules at that step, then authorizes it with the permissions of     *)
(* that SDID. Authorized requests stay in flight until they complete.      *)
(* IOFENCE_SD(S) (proposed): every configuration write before it is        *)
(* observed, and every request classified under an SDID of S and          *)
(* authorized before it has completed. IOFENCE (global): the same for all. *)
(*                                                                         *)
(* Software does one change, then a fence chosen by STRATEGY, then relies *)
(* on the change: Safe = no request authorized under a withdrawn right is  *)
(* still in flight once the fence has completed.                           *)
(*   CHANGE "mpt"  : SD s1 loses page p (MPT update + MPTINVAL for s1)     *)
(*          "sdcl" : device d moves from SD s1 to SD s2 (SDCL rule change)  *)
(*          "share": page p withdrawn from both s1 and s2                   *)
(*   STRATEGY "global" | "changed" (the SDIDs whose rights changed: s1;    *)
(*            for "sdcl" the new SDID s2 and the old s1) | "target" (only  *)
(*            the SDID the software names first: s1 for mpt and share,     *)
(*            s2, the new owner, for sdcl)                                 *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets
CONSTANTS CHANGE, STRATEGY, MaxInf
SDs == {"s1", "s2"}
Devs == {"d", "e"}                 \* e is a device of s2 that never moves
Pages == {"p", "q"}
VARIABLES sdcl, perm, inf, phase, withdrawn
vars == <<sdcl, perm, inf, phase, withdrawn>>
Init == /\ sdcl = [x \in Devs |-> IF x = "d" THEN "s1" ELSE "s2"]
        /\ perm = [s \in SDs |-> IF CHANGE = "share" THEN {"p", "q"} ELSE IF s = "s1" THEN {"p", "q"} ELSE {"q"}]
        /\ inf = {} /\ phase = "before" /\ withdrawn = {}
\* a request of device x on page g, classified and authorized now
Request(x, g) == /\ g \in perm[sdcl[x]] /\ Cardinality(inf) < MaxInf
                 /\ inf' = inf \cup {[dev |-> x, sd |-> sdcl[x], pg |-> g]}
                 /\ UNCHANGED <<sdcl, perm, phase, withdrawn>>
Complete(t) == /\ t \in inf /\ inf' = inf \ {t} /\ UNCHANGED <<sdcl, perm, phase, withdrawn>>
\* the change; withdrawn records the (device, page) or (SDID, page) rights that end
Change == /\ phase = "before" /\ phase' = "changed"
          /\ CASE CHANGE = "mpt"   -> perm' = [perm EXCEPT !["s1"] = @ \ {"p"}] /\ UNCHANGED sdcl
                                      /\ withdrawn' = {[sd |-> "s1", dev |-> "*", pg |-> "p"]}
               [] CHANGE = "sdcl"  -> sdcl' = [sdcl EXCEPT !["d"] = "s2"] /\ UNCHANGED perm
                                      /\ withdrawn' = {[sd |-> "s1", dev |-> "d", pg |-> g] : g \in Pages}
               [] CHANGE = "share" -> perm' = [s \in SDs |-> perm[s] \ {"p"}] /\ UNCHANGED sdcl
                                      /\ withdrawn' = {[sd |-> s, dev |-> "*", pg |-> "p"] : s \in SDs}
          /\ UNCHANGED inf
FenceSet == CASE STRATEGY = "global"  -> SDs
              [] STRATEGY = "changed" -> (CASE CHANGE = "mpt" -> {"s1"} [] CHANGE = "sdcl" -> {"s1", "s2"}
                                               [] OTHER -> {"s1", "s2"})
              [] STRATEGY = "old_only" -> (CASE CHANGE = "share" -> {"s1", "s2"} [] OTHER -> {"s1"})
              [] OTHER                -> (CASE CHANGE = "sdcl" -> {"s2"} [] OTHER -> {"s1"})
\* the fence completes once every request classified under its set and issued before it is done
Fence == /\ phase = "changed" /\ (\A t \in inf : t.sd \notin FenceSet) /\ phase' = "fenced"
         /\ UNCHANGED <<sdcl, perm, inf, withdrawn>>
Next == \/ \E x \in Devs, g \in Pages : Request(x, g)
        \/ \E t \in inf : Complete(t)
        \/ Change \/ Fence
Spec == Init /\ [][Next]_vars
Covered(t, w) == t.sd = w.sd /\ t.pg = w.pg /\ (w.dev = "*" \/ w.dev = t.dev)
Safe == phase = "fenced" => ~(\E t \in inf, w \in withdrawn : Covered(t, w))
=============================================================================
