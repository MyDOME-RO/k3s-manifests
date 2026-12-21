# Contributing

Use an issue-driven, short-lived branch and pull request workflow. The `main`
branch is the Flux production source: merging a change can deploy it.

## Issues and branches

1. Create a bug, feature or optimization issue using the appropriate template.
   Define observable acceptance criteria and include a baseline for performance
   work. Never include credentials, private keys or unsanitized sensitive logs.
2. Keep changes focused on one issue. For related pull requests, link each one
   with `Refs #123`; use `Closes #123` only on the pull request that completes
   the issue. GitHub closes linked issues when that pull request merges into
   the default branch.
3. Create a short-lived branch from an up-to-date `main`:

   ```sh
   git fetch origin
   git switch -c feat/123-short-description origin/main
   ```

   Use `feat/123-description` for features, `fix/123-description` for bugs,
   and `perf/123-description` for optimizations. Use `docs/` or `chore/` for
   other work. Dependabot and Renovate updates may use their own branch names
   and do not require a separate issue for each routine dependency update.
4. Make small commits with descriptive [Conventional Commit](https://www.conventionalcommits.org/)
   subjects, for example `fix(monitoring): correct target discovery`. Do not
   commit plaintext Secrets; follow the SOPS instructions in the README.

## Pull requests and deployment

1. Push the branch and open a pull request against `main`. Complete the
   pull-request template, link the issue, describe tests and provide a rollback
   plan. Request review when useful; self-authored pull requests cannot receive
   the author's own approval.
2. Run the relevant checks locally and wait for the **YAML, Kustomize and
   schemas** GitHub Actions check to pass. See [manifest validation](README.md#manifest-validation)
   for what the check covers and its limitations. Resolve failures rather than
   bypassing validation.
3. Merge only through a pull request after the acceptance criteria are met.
   Squash merging is recommended for a focused history. Delete the branch
   after merging.
4. Check Flux reconciliation and the affected workloads after the merge.
   If necessary, revert the pull request through another validated pull request.

The intended `main` protection requires pull requests and the validation check,
with no mandatory approval, and applies to administrators. Force pushes and
branch deletion should be disabled. Repository administrators manage these
settings in GitHub; changing a file here does not apply branch protection.
