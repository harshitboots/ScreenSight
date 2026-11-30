# Releasing ScreenSight

1. Bump the version in `pyproject.toml` and `src/screensight/__init__.py`, and move the
   `[Unreleased]` notes in `CHANGELOG.md` under the new version.
2. Merge to `main`, then tag and push:

   ```bash
   git tag v0.2.0
   git push origin v0.2.0
   ```

3. The **Release** workflow builds `ScreenSight.exe` (Windows, self-installing), the wheel
   and the sdist, and attaches them to a GitHub Release.

The permanent download link always points at the newest release:
<https://github.com/harshitboots/ScreenSight/releases/latest/download/ScreenSight.exe>

## Building the exe locally

```powershell
pip install -e ".[app]" pyinstaller
python packaging/build_exe.py      # -> dist/ScreenSight.exe
```

## One-time PyPI setup (enables `pip install screensight`)

1. Create an account at <https://pypi.org> and turn on 2FA.
2. Go to **Your account → Publishing → Add a new pending publisher** and enter:
   - PyPI project name: `screensight`
   - Owner: `harshitboots` · Repository: `ScreenSight`
   - Workflow name: `release.yml` · Environment: `pypi`
3. In GitHub: **Settings → Environments → New environment** named `pypi`.
4. In GitHub: **Settings → Secrets and variables → Actions → Variables** add
   `PYPI_PUBLISH` = `true`.
5. Re-run the Release workflow for the tag (or push the next tag).

No API token is stored anywhere: PyPI trusts this workflow directly.

## Windows SmartScreen

The exe isn't code-signed, so the first time someone runs it Windows may show
"Windows protected your PC". Click **More info → Run anyway**. Signing the exe (an
OV/EV code-signing certificate, or Azure Trusted Signing) removes this warning.
