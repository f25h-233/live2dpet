Live2D Model Directory
======================

Place your Live2D Cubism model files here.

The application supports both **Cubism 2.x** (`model.json` + `.moc`) and **Cubism 3+** (`*.model3.json` + `.moc3`) model formats.

Quick Start
-----------
1. Download a free sample model from the Live2D official site:
   https://www.live2d.com/en/download/sample-data/

2. Extract the model folder into this directory. For example:

   **Cubism 3+ format:**
   ```
   frontend/models/<model-name>/
     ├── <model-name>.model3.json
     ├── <model-name>.moc3
     ├── textures/
     └── motions/
   ```

   **Cubism 2.x format:**
   ```
   frontend/models/<model-name>/
     ├── model.json
     ├── data/
     │   ├── model.moc
     │   ├── textures/
     │   ├── motions/
     │   ├── expressions/
     │   └── physics.json
   ```

3. Set `frontend.model_name` in `config.yaml` to your model folder name:
   ```yaml
   frontend:
     model_name: "your-model-folder-name"
   ```

4. The app will automatically load the model on next launch.

Model Structure Requirements
----------------------------
**Cubism 3+ models require at least:**
  - `<name>.model3.json`    Main model descriptor
  - `<name>.moc3`           Model binary
  - `textures/`             Texture images

**Cubism 2.x models require at least:**
  - `model.json`            Main model descriptor
  - `data/model.moc`        Model binary
  - `data/textures/`        Texture images

Optional but recommended:
  - `motions/`              Animation files (`.motion3.json` or `.mtn`)
  - `expressions/`          Expression files (`.exp3.json` or `.exp.json`)
  - `physics.json`          Physics simulation
  - `pose.json`             Default pose

Fallback Mode
-------------
When no model is found, the app renders a cute placeholder character.
This lets you verify the window and tray are working before adding a model.
