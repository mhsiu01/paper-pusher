# paper-pusher

Start with one paper, the **seed**. Blue dots show its references. Orange dots show papers that cite it. Each dot shows a paper’s publication date and citation count.

![Citation timeline with the SPECTER seed outlined, its references in blue, and papers that cite it in orange](docs/screenshots/citation-map.png)

## Set up

From the repository root, use [uv](https://docs.astral.sh/uv/guides/tools/) with Python 3.12 or later. Install `full` for figures and text embeddings.

```sh
uv tool install '.[full]'
paper-pusher example
```

Open the address printed in the terminal. The offline example uses a temporary map. Press **Ctrl-C** to stop the server.

## Map a paper

Add a DOI, arXiv ID, or link. This example fetches SPECTER’s references and up to 200 citing papers:

```sh
paper-pusher add 2004.07180 --max-citing 200
paper-pusher serve
```

Run `paper-pusher serve` again to reopen your saved map.

Click a title under **Seeds** to highlight its links. Drag to pan and scroll to zoom.

## Read a paper

Click a dot to see its abstract and available figures in the sidebar. Choose **Add as seed** to explore that paper’s citations too.

![SPECTER selected on the timeline, with its abstract, paper links, and four figure thumbnails in the sidebar](docs/screenshots/paper-details.png)

Click a thumbnail to open the gallery. Use **←** and **→** to browse figures and **+** and **−** to zoom.

![Figure gallery displaying the SPECTER and SciBERT plots side by side, with the caption and zoom controls](docs/screenshots/figure-gallery.png)

Abstract and figures: [Cohan et al., SPECTER (ACL 2020)](https://aclanthology.org/2020.acl-main.207/).

[AGPL-3.0](LICENSE)
