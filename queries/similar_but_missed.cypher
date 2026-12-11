// A reviewer caught an injected bug, then missed the same bug type in a SIMILAR_TO neighbour (neutral prompt).
MATCH (v:Reviewer)-[r1:REVIEWED]->(a:Sample)-[sim:SIMILAR_TO]->(b:Sample)<-[r2:REVIEWED]-(v),
      (a)-[:HAS_BUG]->(bt:BugType)<-[:HAS_BUG]-(b)
WHERE bt.name <> 'natural'
  AND r1.prompt = 'neutral' AND NOT r1.run_id STARTS WITH 'personas'
  AND r2.prompt = 'neutral' AND NOT r2.run_id STARTS WITH 'personas'
  AND r1.verdict = 'BUG' AND r2.verdict <> 'BUG'
RETURN v.name AS reviewer, bt.name AS bug_type, a.sample_id AS caught_in, b.sample_id AS missed_in,
       round(sim.score, 3) AS similarity
ORDER BY similarity DESC, reviewer
LIMIT 20
