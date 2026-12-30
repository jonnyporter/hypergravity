# Hypergravity for Windows

Extract the whole ZIP before running Hypergravity.exe. Keep server and bin beside it. You can move this folder as a unit. Sessions and settings live in your Windows user profile.

This x64 build is unsigned. Check the SHA-256 of the downloaded ZIP against a trusted copy of SHA256SUMS-windows.txt. Windows may warn about an unknown publisher. Do not turn off Windows security protections.

## Start

1. Install Git 2.38 or newer for project merges and make sure Microsoft Edge WebView2 is available.
2. Open Hypergravity.exe and choose a project. Choose **Confirm** to review commands and edits before they run. **Auto** can run commands on its own.
3. Use an agent you have installed, connect LM Studio or configure a compatible local model. Third-party services may charge for use.
4. For the terminal client, run `.\bin\hyg.cmd --version` from this folder.

## Optional Radeon inference

The Windows package includes Perigee for the RX 7900 family. We tested the RX 7900 XTX with 24 GiB. Install the matching AMD HIP runtime with amdhip64_7.dll. Models and drivers are separate downloads.

Set HYPERGRAVITY_RUNTIME to a directory you control and put the following files in its models subfolder. Restart Hypergravity after changing environment variables.

- Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf
- dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf for optional speculative decoding

To use DFlash, open **Settings → Models**, enable **Use helper models** and reload Muse. If the model does not fit, close other GPU apps or lower the context length.

See **About → Licenses**, LICENSE and NOTICE for terms. The portable files are listed in SHA256SUMS.txt.
