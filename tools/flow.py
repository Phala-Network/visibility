"""Draw one flow of specification/flows.json as an inline SVG: flow.svg(flow)

Nodes sit on a grid, so the drawing is the same every time and nothing overlaps: an edge leaves the side of a
box that faces its target, runs straight (or with one right angle when `elbow` is set), and carries only the
number of its step. The steps themselves are text beside the drawing. Colours come from the page's CSS through
the classes `node <kind>`, `box`, `edge` and `badge`. Standard library only.
"""
import html

W, H = 196, 80          # a node
GAP_X, GAP_Y = 80, 78   # between nodes
PAD = 18                # a box around its nodes
TOP = 42                # room above the first row for a box title
LANE = 16               # between two edges that join the same pair of nodes
KINDS = ("repo", "evidence", "party", "private", "step")


def _place(node):
    return 24 + node["col"] * (W + GAP_X), TOP + node["row"] * (H + GAP_Y)


def _line(points, dashed):
    path = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in points)
    (x1, y1), (x2, y2) = points[-2], points[-1]
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    head = [(x2, y2), (x2 - 9 * ux + 4.5 * uy, y2 - 9 * uy - 4.5 * ux), (x2 - 9 * ux - 4.5 * uy, y2 - 9 * uy + 4.5 * ux)]
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    return (f'<path d="{path}" fill="none"{dash}/>'
            f'<polygon points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in head)}"/>')


def _edge(edge, nodes):
    (ax, ay), (bx, by) = _place(nodes[edge["from"]]), _place(nodes[edge["to"]])
    shift = edge.get("lane", 0) * LANE
    if edge.get("elbow"):  # sideways from the source, then straight up or down into the target
        y = ay + H / 2
        x = bx + W / 2
        start = (ax if bx < ax else ax + W, y)
        points = [start, (x, y), (x, by + H if by < ay else by)]
        badge = ((start[0] + x) / 2, y)
    elif abs(ax - bx) < 1:  # one above the other
        x = ax + W / 2 + shift
        points = [(x, ay + H), (x, by)] if by > ay else [(x, ay), (x, by + H)]
        badge = (x, (points[0][1] + points[1][1]) / 2)
    else:
        left_to_right = bx > ax
        points = [(ax + W if left_to_right else ax, ay + H / 2 + shift), (bx if left_to_right else bx + W, by + H / 2 + shift)]
        badge = ((points[0][0] + points[1][0]) / 2, (points[0][1] + points[1][1]) / 2)
    number = (f'<g class="badge"><circle cx="{badge[0]:.1f}" cy="{badge[1]:.1f}" r="10"/>'
              f'<text x="{badge[0]:.1f}" y="{badge[1] + 4:.1f}" text-anchor="middle">{edge["n"]}</text></g>')
    return f'<g class="edge">{_line(points, edge.get("dashed"))}</g>{number}'


def svg(flow):
    nodes = {node["id"]: node for node in flow["nodes"]}
    width = 48 + max(_place(node)[0] - 24 + W for node in flow["nodes"])
    height = TOP + max(_place(node)[1] - TOP + H for node in flow["nodes"]) + PAD + 8
    out = [f'<svg role="img" aria-label="{html.escape(flow["summary"])}" viewBox="0 0 {width:.0f} {height:.0f}" '
           f'width="100%" style="max-width:{width:.0f}px" xmlns="http://www.w3.org/2000/svg">']
    for box in flow.get("boxes", []):
        places = [_place(nodes[name]) for name in box["nodes"]]
        x1, y1 = min(x for x, _ in places) - PAD, min(y for _, y in places) - PAD - 18
        x2, y2 = max(x for x, _ in places) + W + PAD, max(y for _, y in places) + H + PAD
        out.append(f'<g class="box"><rect x="{x1:.1f}" y="{y1:.1f}" width="{x2 - x1:.1f}" height="{y2 - y1:.1f}" rx="12"/>'
                   f'<text x="{x1 + 12:.1f}" y="{y1 + 16:.1f}">{html.escape(box["title"])} · attested</text></g>')
    out += [_edge(edge, nodes) for edge in flow["edges"]]
    for node in flow["nodes"]:
        x, y = _place(node)
        lines = node.get("lines", [])
        first = y + H / 2 - 7 * len(lines) + 4
        text = f'<text class="title" x="{x + W / 2:.1f}" y="{first:.1f}" text-anchor="middle">{html.escape(node["title"])}</text>'
        text += "".join(f'<text x="{x + W / 2:.1f}" y="{first + 17 * (index + 1):.1f}" text-anchor="middle">{html.escape(line)}</text>'
                        for index, line in enumerate(lines))
        out.append(f'<g class="node {node["kind"]}"><rect x="{x:.1f}" y="{y:.1f}" width="{W}" height="{H}" rx="8"/>{text}</g>')
    return "".join(out) + "</svg>"


def problems(document):
    """What is wrong with a flows.json document, as a list of sentences."""
    found = []
    for flow in document.get("flows", []):
        name = flow.get("id", "?")
        nodes = {node["id"]: node for node in flow.get("nodes", [])}
        cells = [(node["col"], node["row"]) for node in nodes.values()]
        if len(set(cells)) != len(cells):
            found.append(f"flow {name}: two nodes share a cell")
        for node in nodes.values():
            if node.get("kind") not in KINDS:
                found.append(f"flow {name}: node {node['id']} has no known kind")
        for box in flow.get("boxes", []):
            found += [f"flow {name}: box {box['title']} names unknown node {node}" for node in box["nodes"] if node not in nodes]
        steps = len(flow.get("steps", []))
        used = set()
        for edge in flow.get("edges", []):
            if edge["from"] not in nodes or edge["to"] not in nodes:
                found.append(f"flow {name}: an edge names an unknown node")
            elif not 1 <= edge.get("n", 0) <= steps:
                found.append(f"flow {name}: edge {edge['from']} -> {edge['to']} has no step")
            used.add(edge.get("n"))
        found += [f"flow {name}: step {number} has no edge" for number in range(1, steps + 1) if number not in used]
    return found
