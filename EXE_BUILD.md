# OpenPDF EXE Build

## Build on this computer

1. Activate or use the existing `.venv`.
2. Install build dependency:
   `.\.venv\Scripts\python.exe -m pip install pyinstaller`
3. Build:
   `.\build_exe.bat`

The output folder is `dist\OpenPDF`.

## Deliver to a new computer

Copy the whole `dist\OpenPDF` folder to the new Windows computer and run:

`OpenPDF.exe`

Do not copy only the `.exe` file. The bundled folder also contains runtime files and configs.

## First run notes

- The program will create missing `runs\...` folders automatically next to the exe.
- `configs\app.yaml` is bundled into the app folder.
- The target computer still needs network access to your model endpoint.
- The API key can be entered in the UI, or preconfigured in `configs\app.yaml`.
