-------------------------- MODULE ContractLifecycle --------------------------
(***************************************************************************)
(* RV-IOTC v0.3: life cycle of timing contracts, with the clock state.     *)
(* A component has CAP classes. Each contract c asks for a bound Want[c]. *)
(* The bound a contract can get grows with the number n of contracts that *)
(* hold resources: Bound(n) = Base + n (any monotone interference works). *)
(* States: free, reserved, active, violated, suspended, releasing,        *)
(* released. Every state from reserved to releasing holds resources.      *)
(* A released contract may ask again (reuse of the resources).            *)
(*   BUGGY_COUNT    : only reserved and active hold resources (v0.1)       *)
(*   BUGGY_PRESERVE : admission does not re-check the held contracts (v0.1)*)
(* v0.3: the reference clock is in or out of its declared range (clk).    *)
(* A change out of range suspends every active contract in the same step. *)
(* Request, Activate and Resume require the clock in range.              *)
(*   BUGGY_CLOCK    : Request and Activate do not look at the clock (v0.2, *)
(*                    defect D); Resume does not either                   *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets
CONSTANTS Contracts, CAP, Base, Want, BUGGY_COUNT, BUGGY_PRESERVE, BUGGY_CLOCK
VARIABLES st, inflight, clk
vars == <<st, inflight, clk>>
ClockGate == BUGGY_CLOCK \/ clk = "ok"
\* requested bounds of the checked instance (used through Want <- WantDef in the configuration)
WantDef == [c \in Contracts |-> IF c = "c1" THEN 2 ELSE 3]
Holding == {"reserved", "active", "violated", "suspended", "releasing"}
Counted == IF BUGGY_COUNT THEN {"reserved", "active"} ELSE Holding
Held == {c \in Contracts : st[c] \in Holding}
Bound(n) == Base + n
Init == st = [c \in Contracts |-> "free"] /\ inflight = [c \in Contracts |-> FALSE] /\ clk = "ok"
Request(c) ==
    /\ st[c] \in {"free", "released"}
    /\ ClockGate
    /\ LET n == Cardinality({x \in Contracts : st[x] \in Counted}) + 1
           m == n            \* v0.1 computed the bounds over the same (counted) set
       IN /\ n <= CAP
          /\ Bound(m) <= Want[c]
          /\ BUGGY_PRESERVE \/ \A x \in {y \in Contracts : st[y] \in Counted} : Bound(m) <= Want[x]
    /\ st' = [st EXCEPT ![c] = "reserved"] /\ UNCHANGED <<inflight, clk>>
Activate(c) == st[c] = "reserved" /\ ClockGate /\ st' = [st EXCEPT ![c] = "active"]
               /\ inflight' = [inflight EXCEPT ![c] = TRUE] /\ UNCHANGED clk
Violate(c)  == st[c] = "active" /\ st' = [st EXCEPT ![c] = "violated"] /\ UNCHANGED <<inflight, clk>>
Suspend(c)  == st[c] = "active" /\ st' = [st EXCEPT ![c] = "suspended"] /\ UNCHANGED <<inflight, clk>>
Resume(c)   == st[c] = "suspended" /\ ClockGate /\ st' = [st EXCEPT ![c] = "active"] /\ UNCHANGED <<inflight, clk>>
Release(c)  == st[c] \in {"reserved", "active", "violated", "suspended"}
               /\ st' = [st EXCEPT ![c] = "releasing"] /\ UNCHANGED <<inflight, clk>>
Drain(c)    == st[c] = "releasing" /\ inflight[c] /\ inflight' = [inflight EXCEPT ![c] = FALSE]
               /\ UNCHANGED <<st, clk>>
Finish(c)   == st[c] = "releasing" /\ ~inflight[c] /\ st' = [st EXCEPT ![c] = "released"]
               /\ UNCHANGED <<inflight, clk>>
\* the clock leaves its range: every active contract is suspended in the same step
ClockBad    == clk = "ok" /\ clk' = "bad"
               /\ st' = [c \in Contracts |-> IF st[c] = "active" THEN "suspended" ELSE st[c]]
               /\ UNCHANGED inflight
ClockOK     == clk = "bad" /\ clk' = "ok" /\ UNCHANGED <<st, inflight>>
Next == \/ \E c \in Contracts : Request(c) \/ Activate(c) \/ Violate(c) \/ Suspend(c) \/ Resume(c)
                                \/ Release(c) \/ Drain(c) \/ Finish(c)
        \/ ClockBad \/ ClockOK
Spec == Init /\ [][Next]_vars
LSpec == Spec /\ \A c \in Contracts : WF_vars(Drain(c)) /\ WF_vars(Finish(c))
\* resources are never given twice, including to a contract that still drains
ResourceSafety == Cardinality(Held) <= CAP
\* a later admission never breaks the bound granted to a contract that holds resources
BoundsPreserved == \A c \in Held : Bound(Cardinality(Held)) <= Want[c]
\* a contract is never released while requests of it are still in flight
NoReleaseInFlight == \A c \in Contracts : st[c] = "released" => ~inflight[c]
\* v0.3 (defect D): no contract is active while the clock is out of its declared range
ActiveImpliesClockOK == \A c \in Contracts : st[c] = "active" => clk = "ok"
ReleaseEnds == \A c \in Contracts : [](st[c] = "releasing" => <>(st[c] = "released"))
=============================================================================
