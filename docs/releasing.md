# Releasing

Releases go to [PyPI](https://pypi.org/project/jimaku-cli/) as `jimaku-cli`. Pushing a version tag
publishes at once, and PyPI never accepts the same version twice. Fix a bad release with a new
version.

1. Bump the version on `main`. This rewrites `pyproject.toml` and `uv.lock`.

   ```sh
   uv version --bump patch   # or minor, major
   git commit -m "chore: release $(uv version --short)" -- pyproject.toml uv.lock && git push
   ```

2. Wait for CI to pass on that exact commit.

3. Tag it. Nothing compares the tag with the version: the upload is whatever `pyproject.toml` says at
   the tagged commit.

   ```sh
   git tag -a "v$(uv version --short)" -m "v$(uv version --short)"
   git push origin "v$(uv version --short)"
   ```

4. After the PyPI upload succeeds, create the GitHub release. There is no changelog file; the
   `Changelog` project URL points to the releases page.

   ```sh
   gh release create "v$(uv version --short)" --verify-tag --generate-notes
   ```

## The workflow

Keep `.github/workflows/release.yml` in step with the uv guide linked at its top instead of
redesigning it.

PyPI Trusted Publishing accepts the workflow's OIDC token for owner `jtkehler`, repository
`jimaku-cli`, workflow `release.yml` and environment `pypi`. There is no API token. Renaming the
workflow file or the environment breaks publishing until the publisher on PyPI is changed to match.
