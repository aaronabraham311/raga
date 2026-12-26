# Third-party notices

Raga's original source is licensed under MIT. Third-party components retain their own copyright, license, and attribution requirements.

## Studio browser assets

The browser build includes the following components. Complete license texts are supplied with the exported client under `licenses/`; alphaTab and Bravura retain their existing license files under `notation/`.

| Component                                                 | License                                          | Upstream source                                                             |
| --------------------------------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------- |
| alphaTab 1.9.0                                            | MPL-2.0                                          | [alphaTab v1.9.0 source](https://github.com/CoderLine/alphaTab/tree/v1.9.0) |
| Bravura                                                   | SIL Open Font License 1.1                        | [Bravura](https://github.com/steinbergmedia/bravura)                        |
| DM Sans, supplied by `@fontsource-variable/dm-sans` 5.3.1 | SIL Open Font License 1.1                        | [DM Fonts](https://github.com/googlefonts/dm-fonts)                         |
| Manrope, supplied by `@fontsource-variable/manrope` 5.3.2 | SIL Open Font License 1.1                        | [Manrope](https://github.com/googlefonts/manrope)                           |
| Lucide React 1.95.0, including its Feather-derived icons  | ISC and MIT                                      | [Lucide](https://github.com/lucide-icons/lucide)                            |
| Next.js 16.5.3                                            | MIT, with separately licensed bundled components | [Next.js v16.5.3](https://github.com/vercel/next.js/tree/v16.5.3)           |
| React and React DOM 19.3.1; Scheduler 0.28.0              | MIT                                              | [React](https://github.com/facebook/react)                                  |
| styled-jsx 5.1.6                                          | MIT                                              | [styled-jsx](https://github.com/vercel/styled-jsx)                          |
| Tailwind CSS 4.1.18                                       | MIT                                              | [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss)                 |
| SWC helpers 0.5.24                                        | Apache-2.0                                       | [SWC](https://github.com/swc-project/swc/tree/main/packages/helpers)        |

The alphaTab JavaScript and Bravura font are copied without modification from the pinned npm distribution. The MPL-covered source is available at the alphaTab version link above. alphaTab's distributed attribution and integrated-library notices remain in the JavaScript. The upstream project also publishes [rendered-score attribution guidance](https://alphatab.net/docs/attribution).

Font copyright notices and complete OFL texts are retained in `licenses/DM-Sans-OFL.txt`, `licenses/Manrope-OFL.txt`, and `notation/Bravura-OFL.txt`. Lucide's complete combined ISC/Feather MIT notice is retained in `licenses/Lucide-LICENSE.txt`.

Next.js's supplied compiled-component license and notice files are preserved under `licenses/next-compiled/`. This includes notices for build/server components as supplied by Next.js; inclusion in that directory does not mean every component executes in the browser.

## Additional MIT notices

alphaTab identifies TinySoundFont and SFZero as integrated libraries. Next.js's legacy browser polyfill includes core-js, object-assign, and whatwg-fetch. The following copyright notices and MIT terms apply to these components:

- [TinySoundFont](https://github.com/schellingb/TinySoundFont): Copyright (C) 2017, 2018 Bernhard Schelling; upstream license also states Copyright (C) 2017-2023 Bernhard Schelling, based on SFZero.
- [SFZero](https://github.com/stevefolta/SFZero): Copyright (C) 2012 Steve Folta.
- [core-js 3.38.1](https://github.com/zloirock/core-js/blob/v3.38.1/LICENSE): Copyright (c) 2014-2024 Denis Pushkarev.
- [object-assign 4.1.1](https://github.com/sindresorhus/object-assign/blob/v4.1.1/license): Copyright (c) Sindre Sorhus <sindresorhus@gmail.com> (sindresorhus.com).
- [whatwg-fetch 3.0.0](https://github.com/JakeChampion/fetch/blob/v3.0.0/LICENSE): Copyright (c) 2014-2016 GitHub, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Python dependencies and external tools

Python packages are installed separately through `uv.lock`; their own distributions contain their applicable license and bundled-library notices. The direct runtime dependencies are:

| Component           | License of the main project                           | Upstream source                                                |
| ------------------- | ----------------------------------------------------- | -------------------------------------------------------------- |
| Alembic             | MIT                                                   | [Alembic](https://github.com/sqlalchemy/alembic)               |
| FastAPI             | MIT                                                   | [FastAPI](https://github.com/fastapi/fastapi)                  |
| Modal Python client | Apache-2.0                                            | [Modal client](https://github.com/modal-labs/modal-client)     |
| NumPy               | BSD-3-Clause, with additional bundled-component terms | [NumPy](https://github.com/numpy/numpy)                        |
| Pydantic            | MIT                                                   | [Pydantic](https://github.com/pydantic/pydantic)               |
| python-multipart    | Apache-2.0                                            | [python-multipart](https://github.com/Kludex/python-multipart) |
| SciPy               | BSD-3-Clause, with additional bundled-component terms | [SciPy](https://github.com/scipy/scipy)                        |
| SQLAlchemy          | MIT                                                   | [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy)         |
| Uvicorn             | BSD-3-Clause                                          | [Uvicorn](https://github.com/Kludex/uvicorn)                   |

NumPy and SciPy wheels can include numerical libraries and runtime components with separate notices, including runtime exceptions. Their wheel-specific license files must accompany any redistribution of those wheels or an environment containing them. The same requirement to retain applicable notices extends to transitive dependencies and separately installed development tools.

FFmpeg is installed separately and has [build-dependent licensing terms](https://ffmpeg.org/legal.html). Remote provider services, model weights, datasets, recordings, compositions, and song arrangements are not licensed by Raga's MIT license; their own terms and permissions apply.
