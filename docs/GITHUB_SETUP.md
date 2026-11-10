# GitHub Repository Setup Checklist

## Create the remote repository

Create an empty repository named `sentinel` under the team's chosen GitHub owner. Recommended visibility is **Private during development**. Do not ask GitHub to add a README, `.gitignore`, or license; this starter already contains them.

## Repository settings

- Default branch: `main`.
- Merge strategy: squash merging; disable merge commits and rebase merges if the team agrees.
- Automatically delete head branches after merge.
- Add Abdulmalik, Fuad and Ibrahim as collaborators with write access.
- Require pull requests for changes to `main` where branch rules are available.
- Require at least one approval from another contributor.
- Require all CI checks to pass: `Backend (Python 3.12)`, `Backend (Python 3.13)`, and `Frontend`.
- Require conversation resolution before merge.
- Do not allow force pushes to `main`.
- Enable private vulnerability reporting/security advisories if available.

If a repository rule or required-check setting is unavailable on the current GitHub plan, follow the same rule through team process and do not push directly to `main`.

## Create the project board

Create a GitHub Project named **Sentinel Development — Nov/Dec 2026** and use a Board view. Recommended status columns:

1. Backlog
2. Ready
3. In progress
4. In review
5. Blocked
6. Done

Recommended fields:

- **Sprint:** Sprint 1 (Nov 10–16), Sprint 2 (Nov 17–23), Sprint 3 (Nov 24–30), Sprint 4 (Dec 1–7), Final delivery (Dec 8–9).
- **Priority:** P0 (must ship), P1 (important), P2 (stretch).
- **Area:** Backend / Platform, Event Pipeline, Detection, Frontend, AI Investigation, Security / QA, Documentation.
- **Assignee:** use GitHub's native assignee field.
- **Due date:** use GitHub's native date field if available.

Create issues from `docs/SPRINT_BACKLOG.md`, assign one accountable owner, add acceptance criteria, and add each issue to the correct sprint. Keep the backlog IDs (SNT-01 etc.) in issue titles or bodies for traceability.

## Add collaborators

Use each member's GitHub username to invite them. Do not guess usernames from their names. Team members: Abdulmalik (Backend & Platform), Fuad Rahman (Detection & Event Intelligence), Ibrahim Alaya (Frontend & AI Investigation).

## Push the starter project

After downloading and extracting `sentinel-starter.zip`, open a terminal in the extracted `sentinel-starter` folder and run:

```bash
git init -b main
git add .
git commit -m "chore: bootstrap Sentinel monorepo"
git remote add origin https://github.com/<OWNER>/sentinel.git
git push -u origin main
```

Replace `<OWNER>` with the account or organization where the repository was created. Because the initial frontend dependencies could not be resolved from this build environment, the workflow currently runs `npm install`. After a developer has generated and committed `frontend/package-lock.json`, change the CI install command to `npm ci` and enable npm dependency caching.

## First pull request

After the starter commit is pushed, create a small first PR that adds the agreed event contract or initial migration. This confirms branch rules, review, Actions permissions and CI before the team begins parallel feature work.
