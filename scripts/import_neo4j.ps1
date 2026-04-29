$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DemoRoot = Split-Path -Parent $ScriptDir

Push-Location $DemoRoot
try {
    Write-Host "Generating graph CSV and Cypher files..."
    python .\scripts\extract_graph.py

    Write-Host "Starting Neo4j container..."
    docker compose up -d

    Write-Host "Waiting for Neo4j to become ready..."
    $ready = $false
    for ($i = 1; $i -le 36; $i++) {
        cmd /c "docker compose exec -T neo4j cypher-shell -u neo4j -p enterpriseRag2026 ""RETURN 1;"" >nul 2>nul"
        if ($LASTEXITCODE -eq 0) {
            $ready = $true
            break
        }
        Write-Host "Neo4j is not ready yet, retrying ($i/36)..."
        Start-Sleep -Seconds 5
    }

    if (-not $ready) {
        throw "Neo4j did not become ready in time."
    }

    Write-Host "Importing graph into Neo4j..."
    docker compose exec -T neo4j cypher-shell -u neo4j -p enterpriseRag2026 -f /import/import.cypher

    Write-Host "Running validation queries..."
    docker compose exec -T neo4j cypher-shell -u neo4j -p enterpriseRag2026 -f /import/validation_queries.cypher

    Write-Host ""
    Write-Host "Neo4j Browser: http://localhost:17474"
    Write-Host "Username: neo4j"
    Write-Host "Password: enterpriseRag2026"
}
finally {
    Pop-Location
}
