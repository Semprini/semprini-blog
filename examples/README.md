# Examples

Trials that inform features before they get built. One folder per example.

| Example | What it explores |
| --- | --- |
| [data-architecture/](data-architecture/) | Animating a draw.io SVG export with GSAP — camera pans and zooms, connectors that draw and flow. Validates [§6 of the devcast design](../docs/devcast-design.md#6-animated-diagrams). Start with its [FINDINGS.md](data-architecture/FINDINGS.md). |
| [mouth-test/](mouth-test/) | A 17 second narration that takes the avatar's mouth through its shapes. |

## The mouth test

The speech was bought from ElevenLabs once (253 characters) and is stored here, so trying out a
change to the avatar's mouth costs nothing. Put it on a page in your local database:

```
.venv/bin/python examples/mouth-test/mouth_test.py load
```

It prints the page's address. Press play there: the second section says one word for each mouth
shape. `runserver` cannot serve part of a file, so jumping around in the audio does not work
locally; playing from the start does.

`mouth_test.py render` joins the stored clips again after a change to `segmenter.py`. It buys
nothing unless a clip is missing and you add `--buy`.

## Adding another diagram example

1. Make a folder and drop the `.drawio` and its SVG export in it.
2. Copy `build_demo.py`, `diagram-demo.js` and `diagram-demo.css` across, and point the two
   filename constants at the top of `build_demo.py` at the new SVG. Everything else resolves
   relative to the script, so it runs from anywhere.
3. Rewrite the `ID` map and `STEPS` at the top of `diagram-demo.js`. The rest of that file is the
   generic engine — **when the second example lands, lift the engine out to `examples/engine/`
   rather than maintaining two copies.** It was left inline here because splitting it for a single
   example would have been speculative.
4. Build it:

   ```
   PYTHONPATH=<dir with lxml> .venv/bin/python examples/<folder>/build_demo.py
   ```

   `lxml` is not in the project venv — these are throwaway trials, so it is deliberately not a
   project dependency. `uv pip install --target <dir> lxml` is enough.

5. Open the generated `*.animated.html`. `?t=<seconds>` jumps straight to any moment, which is
   also how the screenshots in the findings were taken.
