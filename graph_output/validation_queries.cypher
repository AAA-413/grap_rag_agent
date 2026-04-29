// Validation queries for the demo graph.

// 1. Error impact range.
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name;

// 2. Tables written by the payment callback API.
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name;

// 3. Solutions for the payment callback timeout error.
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool;

// 4. Service dependencies of OrderService.
MATCH (s:Service {name: "OrderService"})-[:DEPENDS_ON]->(dep:Service)
RETURN s.name AS service, collect(dep.name) AS dependencies;

// 5. Incident-related entities.
MATCH (n)-[:RELATED_TO_INCIDENT]->(i:Incident)
WHERE i.incident_id = "INC-20260412-001"
RETURN labels(n) AS labels, n.name AS name;
