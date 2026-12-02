# Head-to-head: code-search MCP vs the GitHub plugin, 10 blind beta questions per repo.
# Only questions whose label exists on the repo's default branch are used (GitHub search cannot see other
# branches): thrs-customer-portal loses bt004,bt005,bt006,bt008,bt013,bt017 for that reason.
# The token stays in this shell: it is taken from `gh auth token` unless the variable is already set.
# Run from the code-search folder.
param([string]$Label = 'gh_eval')
if (-not $env:GITHUB_PERSONAL_ACCESS_TOKEN) { $env:GITHUB_PERSONAL_ACCESS_TOKEN = (gh auth token) }
$py = '.venv\Scripts\python.exe'
$trial = 'scripts\agent\agent_trial.py'
& $py $trial run --label $Label --questions evals\questions\beta\mes-repo.yaml --ids bm001,bm002,bm003,bm004,bm005,bm006,bm007,bm008,bm009,bm010 --arms mcp,github
& $py $trial run --label $Label --questions evals\questions\beta\qms-repo.yaml --ids bq001,bq002,bq003,bq004,bq005,bq006,bq007,bq008,bq009,bq010 --arms mcp,github
& $py $trial run --label $Label --questions evals\questions\beta\material-tracking.yaml --ids bk001,bk002,bk003,bk004,bk005,bk006,bk007,bk008,bk009,bk010 --arms mcp,github
& $py $trial run --label $Label --questions evals\questions\beta\thrs-customer-portal.yaml --ids bt001,bt002,bt003,bt007,bt009,bt010,bt011,bt012,bt014,bt015 --arms mcp,github
