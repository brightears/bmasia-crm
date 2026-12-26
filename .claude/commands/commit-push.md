# Commit and Push Changes

Commit the staged changes, push the branch and open a pull request. Never push to `main`.

## Usage
```
/commit-push [description of changes]
```

Example:
- `/commit-push Fix email template routing`
- `/commit-push Add Valentine's Day campaign`

## Steps

### 1. Pre-flight Checks
```bash
git status
git diff --stat
```
- Show what files will be committed
- If no changes, report "Nothing to commit"

### 2. Stage Changes
Ask user which files to stage:
- Name the files: `git add [files]`, never `git add .` (the repository is public)

### 3. Create Commit
Generate commit message following project conventions:
```bash
git commit -m "$(cat <<'EOF'
[Type]: [Brief description]

[Detailed description if needed]
EOF
)"
```

Types:
- Feature: New functionality
- Fix: Bug fix
- Docs: Documentation
- Refactor: Code restructuring
- Test: Adding tests

### 4. Push to GitHub
```bash
git push -u origin HEAD
gh pr create --base main
```
If the current branch is `main`, make a branch first.

### 5. Report
- Show commit hash
- Show files changed
- Provide the link to the pull request
