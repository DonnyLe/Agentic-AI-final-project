"""Ticket fixes: when a ticket is filed, an agent fixes it in a sandbox and opens a draft PR.

Architecture
------------
    [review.py] ReviewService.approve() --> a FILE_TICKET ActionRecord was written
        --> FixService.ticket_filed()                                  [service.py]
    [api/routes/fixes.py] POST /api/tickets/{id}/fix --> FixService.start(force=True)

    FixService._work()  (background task, one at a time by default)
      +--> load_repo_settings()  the repo picked in the profile panel  [repo_settings.py]
      +--> triage()              R2.1 "needs info" marking, then one LLM call:
      |                          is the wanted change clear? no --> needs_info   [triage.py]
      +--> open_sandbox()        Daytona (domain allow list) or Docker [sandbox.py]
      |      +--> clone          our code, with the token in one command's header only
      |      +--> run_fixer()    deep agent with the sandbox as its backend [agent.py]
      |      +--> run tests      our code re-runs the agent's test command on the final tree
      |      +--> changed_files() git add -A; git diff --cached --raw against the clone
      +--> GitHub.open_draft_pr() blobs, tree, commit, branch, draft PR   [github.py]
                                 (from this process: the token never stays in the sandbox)

    Each step writes the job's status to fix_jobs, which the ticket shows.
"""
