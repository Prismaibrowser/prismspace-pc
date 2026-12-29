# Product

## Register

product

## Users

Everyday AI power users opening PrismSpace as their desktop startpage and daily workspace — running web searches, asking Prism via voice (`Ask Prism` or wake word), capturing quick notes and to-dos, and using guided AI workflows or built-in utilities without needing deep technical or developer setup.

## Product Purpose

Deliver an immediate, calm launchpad from the very first screen (`app/page.tsx`): orient the user with their greeting, clock, and custom wallpaper, put unified web search and AI model/agent prompting (`SearchBar`) directly at thumb and keyboard reach, and keep everyday utilities (`Notepad`, `To-Do`, `Ask Prism`, and `DevSpace` tools below the fold) one scroll or click away. Success means anyone can go from opening PrismSpace to getting an answer, running a search, or launching a task in seconds without configuration overwhelm.

## Brand Personality

- **3-word personality**: Calm, approachable, razor-sharp
- **Voice & tone**: Direct, human, plain-English copy that hides infrastructure details (`SQLite`, keyrings, raw runtime names) unless explicitly inspected in advanced panels.
- **Reference feel**: Raycast (instant command & shortcut responsiveness), Arc (personalizable, atmospheric browser canvas), and Linear (crisp surface hierarchy and restrained state feedback).

## Anti-references

- **Overly technical AI-slop dashboards**: Superfluous status badges (`Ready`, technical tags), walls of helper paragraphs, generic purple-blue AI gradients, and multi-step menus for simple single prompts.
- **Bland browser new-tab extensions**: Flat gray tiles, cookie-cutter widget boxes, and uncrafted defaults.
- **Heavy enterprise command centers**: Startup popups blocking launch, noisy multi-panel telemetry above the fold, and forced cloud-only workflows.

## Design Principles

1. **Launch in one action**: Keep the hero view centered on the clock, greeting, and unified Search/Agent bar so searching, chatting, or opening Prism starts immediately.
2. **Progressive depth, quiet surface**: Keep `DevSpace` tools, multi-agent pipelines, and detailed controls neatly tucked one scroll below the fold or inside focused panels rather than crowding the first viewport.
3. **Plain English over internal jargon**: Write prompts, statuses, approvals, and settings for everyday users first — never surface internal storage or plumbing terminology in primary UI.
4. **Legible over anything personal**: Preserve clear visual separation and contrast across static images, looping video wallpapers, light/dark themes, and narrow desktop windows.
5. **Motion and color signal real state**: Stay quiet at rest and spend high-contrast highlights and motion strictly on active listening, live agent work, focus feedback, and actionable errors.

## Accessibility & Inclusion

- **Baseline**: WCAG 2.1 AA contrast across custom wallpapers, translucent controls, and obsidian panels (`backdrop-blur`, text shadows/scrims, dark/light theme tokens).
- **Keyboard & focus**: Consistent `:focus-visible` outlines (`app/globals.css`), `Enter`-to-launch prompts, `Escape` panel dismissal, and `Ctrl+Shift+Space` global assistant invocation.
- **Screen-reader & motion support**: Descriptive `aria-label` landmarks on the clock, daily quote, wayfinding cue, and icon-only quick actions; full `prefers-reduced-motion` fallbacks for scroll transitions, card animations, and voice visuals, plus text-typing fallbacks whenever microphone access is unavailable.
