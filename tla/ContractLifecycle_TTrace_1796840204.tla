---- MODULE ContractLifecycle_TTrace_1796840204 ----
EXTENDS ContractLifecycle, Sequences, TLCExt, Toolbox, Naturals, TLC

_expression ==
    LET ContractLifecycle_TEExpression == INSTANCE ContractLifecycle_TEExpression
    IN ContractLifecycle_TEExpression!expression
----

_trace ==
    LET ContractLifecycle_TETrace == INSTANCE ContractLifecycle_TETrace
    IN ContractLifecycle_TETrace!trace
----

_inv ==
    ~(
        TLCGet("level") = Len(_TETrace)
        /\
        st = ([c1 |-> "releasing", c2 |-> "reserved", c3 |-> "reserved"])
        /\
        clk = ("ok")
        /\
        inflight = ([c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE])
    )
----

_init ==
    /\ inflight = _TETrace[1].inflight
    /\ clk = _TETrace[1].clk
    /\ st = _TETrace[1].st
----

_next ==
    /\ \E i,j \in DOMAIN _TETrace:
        /\ \/ /\ j = i + 1
              /\ i = TLCGet("level")
        /\ inflight  = _TETrace[i].inflight
        /\ inflight' = _TETrace[j].inflight
        /\ clk  = _TETrace[i].clk
        /\ clk' = _TETrace[j].clk
        /\ st  = _TETrace[i].st
        /\ st' = _TETrace[j].st

\* Uncomment the ASSUME below to write the states of the error trace
\* to the given file in Json format. Note that you can pass any tuple
\* to `JsonSerialize`. For example, a sub-sequence of _TETrace.
    \* ASSUME
    \*     LET J == INSTANCE Json
    \*         IN J!JsonSerialize("ContractLifecycle_TTrace_1796840204.json", _TETrace)

=============================================================================

 Note that you can extract this module `ContractLifecycle_TEExpression`
  to a dedicated file to reuse `expression` (the module in the 
  dedicated `ContractLifecycle_TEExpression.tla` file takes precedence 
  over the module `ContractLifecycle_TEExpression` below).

---- MODULE ContractLifecycle_TEExpression ----
EXTENDS ContractLifecycle, Sequences, TLCExt, Toolbox, Naturals, TLC

expression == 
    [
        \* To hide variables of the `ContractLifecycle` spec from the error trace,
        \* remove the variables below.  The trace will be written in the order
        \* of the fields of this record.
        inflight |-> inflight
        ,clk |-> clk
        ,st |-> st
        
        \* Put additional constant-, state-, and action-level expressions here:
        \* ,_stateNumber |-> _TEPosition
        \* ,_inflightUnchanged |-> inflight = inflight'
        
        \* Format the `inflight` variable as Json value.
        \* ,_inflightJson |->
        \*     LET J == INSTANCE Json
        \*     IN J!ToJson(inflight)
        
        \* Lastly, you may build expressions over arbitrary sets of states by
        \* leveraging the _TETrace operator.  For example, this is how to
        \* count the number of times a spec variable changed up to the current
        \* state in the trace.
        \* ,_inflightModCount |->
        \*     LET F[s \in DOMAIN _TETrace] ==
        \*         IF s = 1 THEN 0
        \*         ELSE IF _TETrace[s].inflight # _TETrace[s-1].inflight
        \*             THEN 1 + F[s-1] ELSE F[s-1]
        \*     IN F[_TEPosition - 1]
    ]

=============================================================================



Parsing and semantic processing can take forever if the trace below is long.
 In this case, it is advised to uncomment the module below to deserialize the
 trace from a generated binary file.

\*
\*---- MODULE ContractLifecycle_TETrace ----
\*EXTENDS ContractLifecycle, IOUtils, TLC
\*
\*trace == IODeserialize("ContractLifecycle_TTrace_1796840204.bin", TRUE)
\*
\*=============================================================================
\*

---- MODULE ContractLifecycle_TETrace ----
EXTENDS ContractLifecycle, TLC

trace == 
    <<
    ([st |-> [c1 |-> "free", c2 |-> "free", c3 |-> "free"],clk |-> "ok",inflight |-> [c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE]]),
    ([st |-> [c1 |-> "reserved", c2 |-> "free", c3 |-> "free"],clk |-> "ok",inflight |-> [c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE]]),
    ([st |-> [c1 |-> "releasing", c2 |-> "free", c3 |-> "free"],clk |-> "ok",inflight |-> [c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE]]),
    ([st |-> [c1 |-> "releasing", c2 |-> "reserved", c3 |-> "free"],clk |-> "ok",inflight |-> [c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE]]),
    ([st |-> [c1 |-> "releasing", c2 |-> "reserved", c3 |-> "reserved"],clk |-> "ok",inflight |-> [c1 |-> FALSE, c2 |-> FALSE, c3 |-> FALSE]])
    >>
----


=============================================================================

---- CONFIG ContractLifecycle_TTrace_1796840204 ----
CONSTANTS
    Contracts = { "c1" , "c2" , "c3" }
    CAP = 2
    Base = 1
    Want <- WantDef
    BUGGY_COUNT = TRUE
    BUGGY_PRESERVE = FALSE
    BUGGY_CLOCK = FALSE

INVARIANT
    _inv

CHECK_DEADLOCK
    \* CHECK_DEADLOCK off because of PROPERTY or INVARIANT above.
    FALSE

INIT
    _init

NEXT
    _next

CONSTANT
    _TETrace <- _trace

ALIAS
    _expression
=============================================================================
\* Generated on Wed Dec 09 19:16:45 CET 2026