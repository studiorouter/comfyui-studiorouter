# Studio Router for ComfyUI

Make and edit video, images and audio in ComfyUI with Seedance, Muse, Wan, GPT Image, Nano Banana, Seed Audio and more, through one [Studio Router](https://studiorouter.com) API key. No GPU needed.

- **One key, multiple providers.** Each generation runs on the cheapest provider for your settings, or on the one you choose.
- **No subscription and no markup on generations.** Failed generations are free.
- **Works with your other nodes.** Images, videos and sounds go in and out as normal ComfyUI connections.

## Install

In ComfyUI Manager, search for **Studio Router**. Or with the command line:

```bash
comfy node install studiorouter
```

Then restart ComfyUI. It needs ComfyUI 0.20 or newer.

## Set up

1. Create an API key at [studiorouter.com/dashboard](https://studiorouter.com/dashboard#keys).
2. In ComfyUI, open **Settings > Studio Router** and paste it.

The key is saved in the settings of your ComfyUI, not in workflows, so you can share those.

## Nodes

| Node | What it does |
| --- | --- |
| **Studio Router Video** | Text to video, first frame, first and last frame, references, edit, extend, upscale, talking photo or video, translate, add sound |
| **Studio Router Image** | Text to image, edit and combine images |
| **Studio Router Audio** | Speech, music and sound effects from text, sound or a new voice for a video, separate a recording into tracks |

Choose a **task**, then a **model**. The node shows what they take. New models appear by themselves when you restart ComfyUI.

You find example workflows in ComfyUI under **Templates > studiorouter**.

## Good to know

- **Price:** the node shows the estimated price while it runs, and its `info` output gives the final cost. Set `max_estimate_usd` to stop before anything starts when the estimate is higher. Current prices: [studiorouter.com/models](https://studiorouter.com/models).
- **A new result:** ComfyUI keeps the last result while nothing changes. Change `seed` to make a new one. Every new result is charged.
- **Stopping:** a generation that has not started is canceled and not charged. One that has started keeps running; run the node again with the same settings to get it, as long as ComfyUI stays open. You also find it in your [projects](https://studiorouter.com/projects).
- **Your files:** connected images, videos and sounds are uploaded to Studio Router and passed to the provider that runs the model.

## Help

[Open an issue](https://github.com/studiorouter/comfyui-studiorouter/issues) or write to [support@studiorouter.com](mailto:support@studiorouter.com).

## License

[MIT](LICENSE)
