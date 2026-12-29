---
name: image-editor
description: Editing images with the image-editor MCP server - cropping, resizing, rotating, flipping, changing the format, compressing, circling or pointing at something, writing on it, blurring or pixelating a part, and removing the background. Use it when the user sends or names an image and asks for any of that, wants a smaller file or another format, or wants to edit an image by hand, which they do on its page.
---

The tools are named `mcp__image-editor__<tool>`. If they aren't there, the plugin is turned off: the user turns it on in Plugins.

## How to work

1. `image` is the file's full path. An attachment's is in its note in the conversation ("saved at …"). It can also be an image of the library: its `id`, or a `path` a tool gave. "The last image I edited": `list_images`.
2. Each tool saves a new version in the library and returns the image, which the user sees in the conversation. The user's own file is never changed. Look at the result before saying it's done: if it missed what was asked, do it again from the version before (its `path`).
3. For several edits in a row, give each tool the `path` the last one returned. The first file's path would start again from the original.
4. Answer in one line with what was done and the new size when it matters ("Cropped to 800 × 600"), and link its page when the user may want to go on by hand.

## Positions

They're from the top left corner. Large images reach you scaled down, so pixels you read off one are wrong: for anything you locate by eye use `unit: "percent"`, percentages of the width and height. Use pixels when the user gave them, or when you work them out from the `width` and `height` a tool returned.

## Which tool

- "Circle this", "point at that", "write X on it": `annotate`, all the shapes in one call. A circle or a rectangle is given by the box it fills, a little larger than what's inside; an arrow points at `x2`, `y2`. Leave `stroke_width` and `font_size` out unless asked: they fit the image.
- Faces, plates, names: `blur_region`, every region in one call. For a password, a card number or anything that must not be recovered, blurring isn't enough: `annotate` with a rectangle that has `fill` (and the same `color`).
- "Make it lighter to send", "under 500 KB": `compress`, with `max_kb` when they gave a limit. A photo in PNG gets much smaller with `format: "webp"`, or `"jpeg"` where it must open anywhere.
- "Remove the background": `remove_background`, with `color` for a plain one ("on white"). The first time it downloads its model (176 MB): tell the user it can take a few minutes. It finds the main subject by itself, so crop first when there are several.
- "Make it square": `crop` with the numbers worked out from its size. `resize` with `stretch` puts it out of proportion.

## Editing by hand

When the user wants to edit an image themselves, or the change is one of taste (drawing, a careful crop), link to the page instead of guessing: `add_image` with its path, then give the link `/pages/image-editor?path=<page_path>`, such as `/pages/image-editor?path=images/12`. What they save there is a new version of the same image: read it with `add_image` and its `id`.
