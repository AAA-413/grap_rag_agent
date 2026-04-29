// Neo4j import script for the enterprise-document Graph RAG demo.
// Copy nodes.csv and relationships.csv into Neo4j import directory before running.

MATCH (n:Entity) DETACH DELETE n;

CREATE CONSTRAINT entity_node_id IF NOT EXISTS
FOR (n:Entity) REQUIRE n.node_id IS UNIQUE;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'API'
MERGE (n:Entity:API {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'DatabaseTable'
MERGE (n:Entity:DatabaseTable {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'ErrorCode'
MERGE (n:Entity:ErrorCode {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'Incident'
MERGE (n:Entity:Incident {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'Runbook'
MERGE (n:Entity:Runbook {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'Service'
MERGE (n:Entity:Service {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'Solution'
MERGE (n:Entity:Solution {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///nodes.csv' AS row
WITH row WHERE row.label = 'Team'
MERGE (n:Entity:Team {node_id: row.node_id})
SET n.name = row.name,
    n.description = row.description,
    n.owner = row.owner,
    n.domain = row.domain,
    n.incident_id = row.incident_id,
    n.tool = row.tool,
    n.source_files = split(coalesce(row.source_files, ''), ';'),
    n.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'AFFECTS'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:AFFECTS]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'CALLS_API'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:CALLS_API]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'DEPENDS_ON'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:DEPENDS_ON]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'EXPOSES_API'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:EXPOSES_API]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'FIXED_BY'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:FIXED_BY]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'HAS_ERROR'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:HAS_ERROR]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'HAS_RUNBOOK'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:HAS_RUNBOOK]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'OWNS'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:OWNS]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'READS_TABLE'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:READS_TABLE]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'RELATED_TO_INCIDENT'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:RELATED_TO_INCIDENT]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

LOAD CSV WITH HEADERS FROM 'file:///relationships.csv' AS row
WITH row WHERE row.type = 'WRITES_TABLE'
MATCH (start:Entity {node_id: row.start_id})
MATCH (end:Entity {node_id: row.end_id})
MERGE (start)-[r:WRITES_TABLE]->(end)
SET r.source_file = row.source_file,
    r.evidence = row.evidence;

MATCH (n:Entity)
RETURN labels(n) AS labels, count(*) AS count
ORDER BY labels;

MATCH ()-[r]->()
RETURN type(r) AS relationship_type, count(*) AS count
ORDER BY relationship_type;
