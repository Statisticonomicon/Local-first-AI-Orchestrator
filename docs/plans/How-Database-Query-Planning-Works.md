# How Database Query Planning Works

## Summary

Query planning is one of the most mature algorithmic areas in databases. The optimiser translates SQL into a relational-algebra tree, applies rewrites that are almost always beneficial, and then searches the space of equivalent physical plans for the one with the lowest estimated cost. That cost depends on cardinality estimates derived from statistics.

Two search algorithms underpin nearly every production optimiser: System R's bottom-up dynamic programming (Selinger et al., 1979) and Graefe's top-down, rule-driven Volcano/Cascades framework (1993/1995).

## The Pipeline

```mermaid
flowchart TD
    subgraph Logical["Logical stages"]
        A["Parser<br/>SQL text to syntax tree"] --> B["Binder<br/>Names and types resolved"]
        B --> C["Rewriter<br/>Heuristic algebraic rules"]
    end
    subgraph Physical["Physical stages"]
        D["Cost-based optimiser<br/>Enumerate, estimate, select"] --> E["Executor<br/>Runs plan, may re-plan"]
    end
    C --> D
    S[("Catalog and statistics<br/>Schema, NDV, histograms")] --> B
    S --> D
```

The first three stages are mostly deterministic. The binder produces a logical plan built from relational-algebra operators: selection σ, projection π, join ⋈ and aggregation γ. The rewriter then applies transformations that pay off in nearly all cases:

- Predicate and projection pushdown.
- Constant folding and view merging.
- Subquery decorrelation, which turns correlated subqueries into joins (Kim 1982, generalised by Neumann & Kemper 2015).
- Converting an outer join to an inner join when a later predicate rejects NULLs.
- Transitive predicate inference: `a = b AND b = 5` implies `a = 5`.
- Join elimination using foreign-key constraints.

There are two architectural schools:

- **Two-phase:** a heuristic rewrite, then a separate cost-based search. Several research optimisers of the 1980s and PostgreSQL work this way.
- **Unified:** Cascades folds rewrites and physical choices into one rule-driven search, as in SQL Server.

## Cost-Based Optimisation: Three Components

Chaudhuri's standard decomposition splits the optimiser into a search space, a cost model and an enumeration strategy.

### Search Space

The search space is every plan equivalent to the query under algebraic identities such as join commutativity and associativity. That set is multiplied by physical choices:

- Access paths: sequential, index, index-only or bitmap scan.
- Join algorithms: nested-loop, index nested-loop, hash or sort-merge.
- Aggregation method: hash or sort.

Join ordering alone explodes. For 10 relations there are 10! = 3,628,800 left-deep orders and (2n−2)!/(n−1)! ≈ 1.76 × 10¹⁰ bushy trees. That is why optimisers often restrict themselves to left-deep trees and avoid Cartesian products.

### Cost Model

Per-operator formulas estimate resource use (I/O, CPU, memory and, in distributed engines, network) from input cardinalities. PostgreSQL is typical: unitless weights where a sequential page read costs 1.0, a random page read 4.0 and processing one tuple 0.01, summed bottom-up. Many systems track startup cost separately from total cost, which matters for `LIMIT` queries.

### Enumeration

Dynamic programming works because of the principle of optimality: the cheapest plan for {A, B, C} is built from the cheapest plans for its subsets.

Selinger's key refinement handles the exception. A costlier subplan can deliver a useful physical property, such as a sort order that enables a later merge join or satisfies `ORDER BY`. So the optimiser keeps the best plan per "interesting order" for each subset.

Cascades generalises this into required physical properties (sort order, partitioning) that are pushed top-down. The optimiser satisfies them either natively or by inserting enforcer operators such as Sort or Exchange.

## Enumeration Algorithms

| Algorithm | Approach | Plan Shapes / Constraints | Complexity | Typical Use |
|---|---|---|---|---|
| System R DP (Selinger et al. 1979) | Bottom-up DP over relation subsets; keeps best plan per interesting order | Left-deep; Cartesian products deferred | O(n·2ⁿ) | Template for classic optimisers |
| DPccp → DPhyp (Moerkotte & Neumann 2006, 2008) | Bottom-up DP enumerating only connected subgraph/complement pairs; DPhyp extends to hypergraphs (complex predicates, outer/semi/anti joins) | Bushy, no Cartesian products | Proportional to the number of such pairs, the lower bound for this DP class | DuckDB, HyPer/Umbra |
| Cascades (Graefe 1995; Volcano 1993) | Top-down rule-driven search over a memo of equivalence groups, with memoisation and branch-and-bound pruning | Whatever the rule set generates | Exponential worst case; pruning makes it practical | SQL Server, Greenplum ORCA, CockroachDB, Apache Calcite |
| IKKBZ (Ibaraki & Kameda 1984; Krishnamurthy, Boral & Zaniolo 1986) | Rank-based ordering, provably optimal under restrictions | Left-deep, acyclic query graph, cost function with the ASI property | O(n²) | Building block for large-query heuristics |
| Greedy / randomised (GOO, Fegaras 1998; PostgreSQL GEQO) | Heuristic or genetic search | Any | Polynomial / tunable | Fallback past a threshold (PostgreSQL: ≥12 FROM items) |
| Adaptive (Neumann & Radke 2018) | Picks exact DP, linearised DP (IKKBZ order + DP, O(n³)) or greedy + DP by query size | Bushy | Scales to very large joins | Umbra |

## Cardinality Estimation: The Weak Link

This is where the methodology is weakest.

### What Optimisers Keep

Statistics are usually row counts, number of distinct values (NDV), null fractions, equi-depth histograms and most-common-value lists. Some systems add multi-column statistics or sketches such as HyperLogLog.

### The Assumptions

Estimates rest on three assumptions:

- Uniformity within histogram buckets.
- Independence between predicates, so selectivities multiply.
- Containment of join-key domains, which gives |R ⋈ S| ≈ |R|·|S| / max(NDV(R.a), NDV(S.a)).

### Why They Fail

These assumptions are routinely false. Correlated columns break independence: with `city = 'Munich' AND country = 'Germany'`, the second predicate is redundant, but the optimiser multiplies it in and underestimates. Skewed join keys break containment. Errors compound multiplicatively across joins; Ioannidis & Christodoulakis (1991) showed they grow exponentially with the number of joins.

### The Evidence

Leis et al. (2015) built the Join Order Benchmark on real, correlated IMDb data. They tested PostgreSQL, HyPer and three commercial systems, and found:

- Every system's estimates were off by orders of magnitude on multi-join queries, mostly as underestimates.
- The cost model mattered far less than the estimates. A deliberately simple cost model fed true cardinalities did about as well as a tuned one.
- The worst regressions were nested-loop joins chosen because an intermediate result was estimated at a handful of rows.

"Optimal plan" therefore means optimal under a model that can be wrong by 10⁴ or more. The realistic goal is to avoid catastrophic plans, not to find the true optimum.

## Distributed Planning

Distributed engines add a physical property, data partitioning: hash, range, broadcast (replicated) or single-node. Exchange operators (Graefe 1990) move data between nodes and act as the enforcers for that property. The extra decisions are:

- **Join strategy:** a broadcast join replicates the small side to every node; a shuffle join hash-repartitions both sides.
- **Split aggregation:** a partial local phase followed by a final global phase.
- **Exchange placement:** positioned to minimise network transfer and tolerate skew.
- **Pushdown:** filters, projections, aggregations and limits go into the storage layer, enabling partition pruning and file or row-group skipping via min/max statistics.
- **Dynamic (runtime) filtering:** the build side of a join produces a key set, range or Bloom filter at runtime and pushes it into the probe-side scan. The literature calls this sideways information passing.

When a source exposes no statistics, the cost-based machinery falls back to heuristics.

## Adaptive and Learned Approaches

### Runtime Hedging

Because estimates are unreliable, systems hedge at runtime:

- **Feedback:** record actual versus estimated cardinalities and correct future estimates (DB2's LEO, Stillger et al. 2001).
- **Mid-query re-optimisation:** re-plan when observed cardinality leaves an expected range (Kabra & DeWitt 1998; DB2 progressive optimisation, Markl et al. 2004).
- **Spark Adaptive Query Execution:** re-plans at shuffle boundaries using statistics from completed stages. It can switch to broadcast joins, coalesce small partitions and split skewed ones.
- **Adaptive operators:** SQL Server's adaptive join chooses hash or nested-loop at runtime based on a row-count threshold.

### Learned Optimisation

The results are mixed:

- Learned cardinality estimators (MSCN, Kipf et al. 2019) and end-to-end learned optimisers (Neo 2019, Balsa 2022) beat classical optimisers on benchmarks. They carry training cost, regression risk and poor tail behaviour.
- The most deployable design is Bao (Marcus et al. 2021). It keeps the classical optimiser and learns, per query, which hint set to apply (for example, "disable nested-loop joins"), using Thompson sampling.
- Production systems remain predominantly classical: DP or Cascades plus statistics, with learned components mostly as steering or estimation add-ons.

## Consolidated Reference

### Key Terms

| Term | Meaning |
|---|---|
| Logical plan | Relational-algebra tree: *what* to compute |
| Physical plan | Operator tree: *how*, meaning algorithms, access paths and data movement |
| Rewriter | Heuristic stage applying almost-always-beneficial equivalences |
| Search space | All plans equivalent to the query under algebraic identities and physical choices |
| Cost model | Formulas estimating resource use per operator from cardinalities |
| Cardinality estimation | Predicting intermediate result sizes from statistics; the dominant error source |
| Selectivity / NDV | Fraction of rows a predicate keeps / number of distinct values in a column |
| Interesting order / physical property | Sort order or partitioning that justifies keeping a costlier subplan |
| Memo / enforcer | Cascades structure grouping equivalent expressions / operator (Sort, Exchange) inserted to satisfy a required property |
| Left-deep vs bushy | Every join's inner input is a base relation vs subtrees allowed on both sides |

### Core Sources

| Source | Contribution |
|---|---|
| Selinger et al. 1979, *Access Path Selection in a Relational Database Management System* | Founded cost-based optimisation: statistics, cost model, bottom-up DP, interesting orders |
| Graefe 1995, *The Cascades Framework for Query Optimization* | Top-down, rule-extensible, memo-based search |
| Chaudhuri 1998, *An Overview of Query Optimization in Relational Systems* | Best short survey; the search space / cost model / enumeration framing |
| Ioannidis & Christodoulakis 1991, *On the Propagation of Errors in the Size of Join Results* | Showed estimation error grows exponentially with join count |
| Leis et al. 2015, *How Good Are Query Optimizers, Really?* | Empirical proof that cardinality estimation, not the cost model, drives bad plans |
| Moerkotte & Neumann 2008, *Dynamic Programming Strikes Back* | DPhyp: efficient bushy-plan DP including non-inner joins |
| Marcus et al. 2021, *Bao: Making Learned Query Optimization Practical* | Practical learned optimisation by steering a classical optimiser |
| Moerkotte, *Building Query Compilers* (book draft) | Comprehensive reference on enumeration algorithms |

### Recommended Reading Order

1. Chaudhuri 1998, for the architecture.
2. Leis et al. 2015, for why it breaks in practice.
