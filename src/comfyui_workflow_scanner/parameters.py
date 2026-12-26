def _text(value):
    return value if isinstance(value, str) else ""


def _number_text(value):
    return str(value) if type(value) in (int, float) else ""


def _source(graph, link):
    match link:
        case [str(key), 0]:
            return graph.get(key, {})
    return {}


def _conditioning(graph, link):
    node = _source(graph, link)
    if node.get("class_type") == "CLIPTextEncode":
        return _text(node["inputs"].get("text"))
    return ""


def _model(graph, link):
    loras = []
    seen = set()
    node = _source(graph, link)
    while node.get("class_type") in ("LoraLoader", "LoraLoaderModelOnly"):
        if link[0] in seen:
            return "", ()
        seen.add(link[0])
        inputs = node["inputs"]
        if name := _text(inputs.get("lora_name")):
            loras.append(name)
        link = inputs.get("model")
        node = _source(graph, link)
    model = ""
    if node.get("class_type") in ("CheckpointLoaderSimple", "CheckpointLoader"):
        model = _text(node["inputs"].get("ckpt_name"))
    return model, tuple(reversed(loras))


def _parameter_groups(graph):
    for key, node in graph.items():
        kind = node["class_type"]
        if kind not in ("KSampler", "KSamplerAdvanced"):
            continue
        inputs = node["inputs"]
        seed_key = "noise_seed" if kind == "KSamplerAdvanced" else "seed"
        model, loras = _model(graph, inputs.get("model"))
        yield f"{kind} #{key}", (
            ("正向提示词", (_conditioning(graph, inputs.get("positive")),)),
            ("负向提示词", (_conditioning(graph, inputs.get("negative")),)),
            ("模型", (model,)),
            ("LoRA", loras),
            ("Seed", (_number_text(inputs.get(seed_key)),)),
            ("Steps", (_number_text(inputs.get("steps")),)),
            ("CFG", (_number_text(inputs.get("cfg")),)),
            ("采样器", (_text(inputs.get("sampler_name")),)),
        )


def generation_parameters(graph):
    return "\n\n".join(
        heading + "\n" + "\n".join(f"{label}：{'、'.join(values)}" for label, values in fields)
        for heading, fields in _parameter_groups(graph)
    )


def parameter_search_values(graph):
    unique_values = dict.fromkeys(
        value
        for _, fields in _parameter_groups(graph)
        for _, values in fields
        for value in values
        if value
    )
    return tuple(value.casefold() for value in unique_values)
