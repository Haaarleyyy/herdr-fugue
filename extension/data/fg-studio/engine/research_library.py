"""Small, self-contained FUGUE guides and editable starting points. No vendor scripts."""

# label, purpose, local recommendation tokens, instructions
GUIDES = {
    "question": ("研究构思", "从现有证据中提炼可证伪的问题", "创新 构思 叙事 假设 novelty",
        "先列研究对象、可控变量、目标和边界。区分已观察到的现象、已有方法和待验证主张。"
        "对每个候选创新点给出最接近的已知基线、替代解释、反例和成本最低的区分实验。缺文献支撑时标记待检索。"),
    "critique": ("批判性审查", "寻找混杂因素、泄漏和不成立的推论", "审查 漏洞 质疑 评审 review",
        "以独立审查者身份先复述最强主张。查混杂变量、选择偏差、未来信息泄漏、指标替换和不对等比较。"
        "逐项给出位置、影响、反证办法及严重程度。明确区分致命问题、可补证问题与写作建议。"),
    "design": ("实验设计", "锁定对照组、消融、种子与判定标准", "实验 对照 消融 设计 ablation",
        "执行之前明确零假设、主指标及方向、比较单位、独立重复次数、随机种子、样本划分和停止条件。"
        "给出最小对照矩阵，只改变要检验的因素。写下会推翻主张的结果、资源预算和异常处理规则，禁止事后挑选最优子集。"),
    "code": ("算法实现", "将方案转成可重跑的实现与测试", "实现 算法 代码 开发 debug",
        "先核对入口、数据形状、单位、依赖版本与现有测试。先构造最小可复现样例，控制随机性，保护原始数据。"
        "按允许范围做最小改动，补正常、边界和失败用例。报告实际执行的命令、退出状态及未测部分。只读时仅给出设计与风险。"),
    "statistics": ("统计分析", "校验样本单位、假设和不确定性", "统计 差异 显著 方差 置信 csv p值",
        "核对样本单位、配对关系、独立性、缺失与排除规则。报告各组样本量、描述统计、效应量、区间与假设检查。"
        "多重比较说明校正，时间相关数据不可当作独立重复。无法计算的项目说明缺失输入，禁止杜撰数值。"),
    "data": ("数据核对", "检查原始数据、异常值和指标口径", "数据 csv 缺失 异常 清洗 预实验",
        "只读检查来源、字段、量纲、主键重复、缺失与异常分布，核对汇总与分母。保留所有失败行并列明排除原因。"
        "每个关键数字给相对文件路径、列、筛选条件和复算方法。不得修改原始数据。"),
    "figures": ("科研绘图", "如实呈现不确定性与可复现图表", "图片 绘图 曲线 可视化 图表 figure",
        "先明确图要回答的问题、输入表与列。标明单位、样本量、误差带含义和缺失值。比较图保持同一尺度或显式披露差别。"
        "采用色盲友好配色且辅以线型或标记。附生成命令、数据出处、实际输出和终尺寸可读性检查。"),
    "writing": ("科学写作", "先组织证据，再写结论与局限", "写作 论文 报告 汇报 稿件 摘要",
        "按问题、方法、观察、解释和局限组织材料。为结果句标明证据文件、表格或文献位置。"
        "严格区分假设与实测、相关与因果、未验证与负结果。上游缺数字时保留明确占位，不编造实验结果。"),
    "sources": ("引用核查", "逐条核对论断、原文与引用位置", "引用 文献 参考 doi 综述",
        "为每条核心论断列出处、页码或图表、原文适用边界及支持程度。标出反例、二手引用和依赖同一数据的来源。"
        "无法取得原文时写明未核实，禁止猜测作者、DOI 和链接。不要擅自将本地材料上传外部服务。"),
    "review": ("同行评审", "从贡献、证据和复现性独立验收", "审稿 评审 验收 终审 一致性 peer",
        "按贡献、方法有效性、定量证据、复现性、局限分别核查。每条重要结论标注支持、部分支持、相悖或未核查及依据。"
        "对照承诺与实际文件，不能以自述完成代替证据。列出需返工的工位、问题位置、可操作的修复要求和验收办法。"),
    "reproduce": ("复现实验", "保留环境、配置、命令与失败记录", "复现 版本 测试 验证 种子",
        "核对输入版本、提交、配置、运行环境和随机种子。记录命令、退出码、产物路径、失败与偏离。"
        "比较新旧结果时说明容许误差。不要把未运行的命令写成已通过，也不要覆盖历史结果。"),
    "defense": ("模拟答辩", "围绕贡献、假设和证据准备追问", "答辩 答疑 演讲",
        "从评委视角提出最难的问题。对每题给出可由现有证据支持的短答、精确证据位置、继续追问及尚缺的验证。"
        "当证据不足时明确承认，区分可以现场澄清和需要后续实验的部分。"),
}


def template(key, name, goal, prompt, plan, critic, roles, rounds=2):
    workers, bindings = [], {"plan": [plan], "critic": [critic], "review": ["review"]}
    for wid, title, skill, kind, writable in roles:
        workers.append(dict(id=wid, name=title, kind=kind, writable=writable))
        bindings["worker:" + wid] = [skill]
    return dict(id=key, name=name, goal=goal, text=prompt, rounds=rounds, workers=workers, bindings=bindings)


TEMPLATES = [
    template("ideas", "创新点会审", "让提案与反例交锋，找出最小验证实验",
             "阅读交接文档和预实验记录，提出可证伪的创新点。审查替代解释，给出共识、未决分歧和下一步最小实验。全程只读。",
             "question", "critique", [("ideas", "研究提案", "question", "research", False),
                                      ("counter", "反例审查", "critique", "research", False)], 3),
    template("design", "实验设计", "拟定对照、消融与预先约定的判定标准",
             "围绕研究假设设计最小对照和消融矩阵。分别核查统计口径与复现条件，列出开跑前必须确认的选择。不启动训练。",
             "design", "critique", [("experiment", "实验规划", "design", "research", False),
                                    ("stats", "统计审查", "statistics", "research", False)]),
    template("develop", "算法开发", "实现、测试，再根据真实结果写报告",
             "先确认接口与验收条件。实现工位完成最小改动，验证工位依赖实现，汇报工位依赖验证。标明实际命令和失败项，不部署、不提交。",
             "design", "critique", [("backend", "算法实现", "code", "code", True),
                                    ("test", "独立验证", "reproduce", "test", True),
                                    ("report", "结果汇报", "writing", "doc", True)]),
    template("analysis", "数据分析与绘图", "从原始表到可复核的统计量与图",
             "检查数据质量和比较口径。统计分析依赖数据核查，绘图依赖统计结果。仅将新结果写入 analysis/ 与 figures/，不得改原始数据。",
             "design", "statistics", [("data", "数据核对", "data", "research", False),
                                       ("stats", "统计分析", "statistics", "code", True),
                                       ("plot", "图表制作", "figures", "code", True)]),
    template("paper", "论文写作", "梳理主张与来源，输出带局限的初稿",
             "核对已提供文献和实验结果。写作工位依赖引用核查，只在 drafts/ 新建初稿。逐项映射结论与证据，不补造缺失数值。",
             "writing", "review", [("refs", "引文核验", "sources", "research", False),
                                   ("report", "论文撰写", "writing", "doc", True)]),
    template("review", "模拟审稿", "独立核对方法、数字与文献",
             "模拟独立审稿。分别评价研究设计、统计和引用。按严重程度列出意见、具体位置、证据和最小修订建议。全程只读。",
             "review", "critique", [("method", "方法评审", "critique", "research", False),
                                    ("stats", "统计评审", "statistics", "research", False),
                                    ("refs", "文献评审", "sources", "research", False)]),
    template("defense", "答辩演练", "模拟评委提问与追问",
             "基于项目材料，模拟评委从贡献和实验两方面提问。每题给简答、证据位置、追问与待补材料。全程只读。",
             "defense", "critique", [("judge", "答辩评委", "defense", "research", False),
                                     ("evidence", "证据核验", "review", "research", False)], 1),
]
