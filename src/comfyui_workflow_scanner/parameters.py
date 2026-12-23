def _text(value):
    return value if isinstance(value, str) else ""


def _number(value):
    return value if type(value) in (int, float) else ""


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
            return "", ""
        seen.add(link[0])
        inputs = node["inputs"]
        if name := _text(inputs.get("lora_name")):
            loras.append(name)
        link = inputs.get("model")
        node = _source(graph, link)
    model = ""
    if node.get("class_type") in ("CheckpointLoaderSimple", "CheckpointLoader"):
        model = _text(node["inputs"].get("ckpt_name"))
    return model, "、".join(reversed(loras))


def generation_parameters(graph):
    groups = []
    for key, node in graph.items():
        kind = node["class_type"]
        if kind not in ("KSampler", "KSamplerAdvanced"):
            continue
        inputs = node["inputs"]
        seed_key = "noise_seed" if kind == "KSamplerAdvanced" else "seed"
        model, loras = _model(graph, inputs.get("model"))
        groups.append("\n".join([
            f"{kind} #{key}",
            f"正向提示词：{_conditioning(graph, inputs.get('positive'))}",
            f"负向提示词：{_conditioning(graph, inputs.get('negative'))}",
            f"模型：{model}",
            f"LoRA：{loras}",
            f"Seed：{_number(inputs.get(seed_key))}",
            f"Steps：{_number(inputs.get('steps'))}",
            f"CFG：{_number(inputs.get('cfg'))}",
            f"采样器：{_text(inputs.get('sampler_name'))}",
        ]))
    return "\n\n".join(groups)
