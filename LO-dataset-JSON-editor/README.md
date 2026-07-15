# LO Dataset JSON Editor

A PyQt6-based GUI editor for the IOL linguistics dataset JSON files in the BPC NLP MIST project.

## Setup

1. Create and activate a virtual environment:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   ```

2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

3. Open `editor.py` in your IDE and run it directly (no CLI arguments needed).

## Optional: JuliaMono Font

The editor uses **JuliaMono** as the monospace font for all text-editing fields, with Courier New as fallback. JuliaMono has excellent Unicode coverage, making it well-suited for linguistic content with IPA characters and non-Latin scripts.

Download and install it from: https://juliamono.netlify.app

Restart the editor after installing for the font to take effect.

## Features

- Browse and filter all 176 IOL problem JSON files from the left panel
- Additionally supports localized/translated instances
- Tabbed editing interface: Overview, Context, Query, Footnote, Answer, Explanation
- Smart answer editor that adapts to `eval_type` (`single`, `multi_any`, `multi_all`)
- Dark / light mode toggle
- Ctrl+S to save; unsaved-changes guard when switching files
- Export to JSOL within one click