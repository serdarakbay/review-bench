// Node and relationship counts: what the graph holds.
MATCH (n) RETURN 'node' AS kind, labels(n)[0] AS name, count(*) AS n
UNION ALL
MATCH ()-[r]->() RETURN 'relationship' AS kind, type(r) AS name, count(*) AS n
