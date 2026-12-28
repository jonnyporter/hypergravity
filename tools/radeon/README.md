# Measure Muse on Windows 11
1. Put these files together in a fresh folder you can write to.
2. Install LM Studio and its lms command. Keep one Muse Glimmer 1.5 30B GGUF and its DFlash-2 GGUF in the models folder.
3. Start LM Studio's local server with all models unloaded. Close other games and GPU apps.
4. Double-click **Measure Muse.cmd**. Check both downloads and type yes once to allow them.
5. Testing takes up to 25 minutes after setup. Restart with the same files to finish interrupted runs.
6. Round 0 shows the first look. WriteTPS includes prompt time. Check Exact, model sizes and failed rows before trusting a lead.
7. For the two fastest settings, open Command Prompt in this folder and type `"Measure Muse.cmd" -Full`.
8. Share only results.json and table.txt. Use a fresh folder when changing models or builds.
9. If discovery fails, use -Models for the main folder, -Draft for the small file and -Key and -DraftKey for their Studio identifiers.
