// Correct samples that 3 or more reviewers call buggy (neutral prompt): suspect references, not just noise.
MATCH (v:Reviewer)-[r:REVIEWED]->(s:Sample {is_buggy: false})
WHERE r.prompt = 'neutral' AND NOT r.run_id STARTS WITH 'personas' AND r.verdict = 'BUG'
WITH s, collect(DISTINCT v.name) AS flagged
WHERE size(flagged) >= 3
MATCH (s)-[:SOLVES]->(t:Task)
RETURN s.dataset AS dataset, t.task_id AS task, size(flagged) AS reviewers, flagged
ORDER BY reviewers DESC, task
LIMIT 25
