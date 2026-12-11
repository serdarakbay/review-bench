// USD per caught injected bug on the paired sets (samples_v1/v2/v3), neutral prompt; cost counts every call.
MATCH (v:Reviewer)-[r:REVIEWED]->(s:Sample)
WHERE r.prompt = 'neutral' AND NOT r.run_id STARTS WITH 'personas'
  AND s.dataset IN ['samples_v1', 'samples_v2', 'samples_v3']
WITH v.name AS reviewer, count(*) AS calls,
     sum(CASE WHEN s.is_buggy THEN 1 ELSE 0 END) AS bugs,
     sum(CASE WHEN s.is_buggy AND r.verdict = 'BUG' THEN 1 ELSE 0 END) AS caught,
     sum(coalesce(r.cost_usd, 0)) AS usd
RETURN reviewer, calls, bugs, caught, round(usd, 4) AS usd,
       CASE WHEN caught = 0 THEN null ELSE round(usd / caught, 5) END AS usd_per_catch
ORDER BY usd_per_catch
