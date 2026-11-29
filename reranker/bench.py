"""精排服务耗时基准测试。

用途：在当前服务器上测 BGE reranker 在不同候选数下的真实耗时，
输出每条候选的平均/中位耗时，判断 32 秒是单篇成本还是固定开销。

用法（在 backend 容器里跑，利用容器内的 RERANKER_URL 和 requests）：

    cd /opt/apps/baby-ai
    docker compose -f docker-compose.server.yml exec -T backend \
        python - < reranker/bench.py

也可以用参数覆盖：

    ... python - --counts 10,6,4 --repeat 3

注意：
- 脚本只发 HTTP 请求，不改服务端代码；
- 第一次调用会包含预热开销，默认丢弃，不计入统计；
- 每档候选数先跑一次丢弃，再跑 repeat 次取均值和中位数。
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time

import requests

DEFAULT_URL = os.getenv("RERANKER_URL", "http://127.0.0.1:8011/rerank")

QUERY = "宝宝持续高烧、眼睛红、草莓舌是什么病"

# 10 篇贴近真实语料的候选（长度 100~400 字，和线上文档量级一致）
DOCS = [
    ("d1", "【儿科其他】孩子舌头有很多小红泡像草莓舌怎么回事？问：孩子舌头有许多小红泡像草莓舌，中间有白色加厚的舌苔，不疼，身体其他地方没有，也没其他症状，孩子大吃大喝，精神状态都没问题，有三四天了。是不是什么猩红热啊。答：根据舌质舌苔，孩子目前偏于胃火，可能最近喝水少、喜欢吃辛辣油腻饮食，致使胃热熏蒸舌头。建议清淡饮食，多喝水，会慢慢转好。这不是猩红热，目前无须用药治疗。"),
    ("d2", "【儿科其他】请问猩红热的临床症状是怎样的？问：猩红热是什么原因导致的，我家宝宝好像有这种症状，请问这是什么疾病，怎样治疗最有效果，这种病可以预防吗？答：猩红热是由溶血性链球菌引起的急性呼吸道传染病，主要发生在冬春两季，2至8岁儿童常见。早期咽部充血、扁桃体肿大，以发热、咽喉痛、头痛、恶心、呕吐为特征。面部充血红肿但无皮疹，唇鼻苍白。皮疹3到5天后消退，消退后出现不同程度的脱皮。应卧床休息，多喝开水，给予营养易消化的饮食，高热时适当退烧。"),
    ("d3", "【营养保健科】宝宝脸发烫应该注意些什么？问：发觉我的小孩有点发烫的症状，但是同时看见孩子的身体上好像出现了一点点红色的疹子，不知道是什么，想问一下专家，宝宝脸发烫应该注意什么。答：孩子发热伴皮疹，常见于幼儿急疹、风疹、猩红热等。先测体温，观察皮疹形态和分布，有无瘙痒、是否压之褪色。体温超过38.5度可按体重使用退烧药，少量多次喝水，保持室内通风。若持续高热超过三天、精神差、拒食，应及时就医。"),
    ("d4", "【内科】孩子如何判断是川崎病？问：孩子是个早产儿，一直以来身体就不是很好，最近持续发烧，眼睛红，嘴唇干裂，舌头像草莓一样，医生说可能是川崎病，想问问怎么判断。答：川崎病诊断主要看持续发热五天以上，加上双眼结膜充血、口唇干红皲裂、草莓舌、躯干皮疹、手足硬肿、颈部淋巴结肿大中的若干项。它和猩红热、腺病毒感染容易混淆，需要做血常规、CRP、血沉和心脏彩超。发病十天内使用丙种球蛋白可以显著降低冠状动脉病变风险，建议尽快到儿科就诊。"),
    ("d5", "【内科】1岁小儿得川崎病之后阿司匹林的剂量？问：性别男，年龄15个月，发烧4天后起皮疹，嘴唇干红，脚掌肿，草莓舌，确诊川崎病，出院后医生让吃阿司匹林，请问剂量怎么掌握。答：川崎病急性期使用大剂量阿司匹林抗炎，退热后改为小剂量抗血小板，具体剂量按体重计算，必须遵医嘱，不要自行加减。用药期间注意观察有无出血倾向、胃肠道不适，定期复查血常规和心脏彩超。"),
    ("d6", "【内科】幼儿急疹的特点是什么？问：我发现孩子在发烧之后，皮肤又出现了好多红色的疹子，朋友说是幼儿急疹，想了解一下这个病有什么特点。答：幼儿急疹典型表现是热退疹出，多见于两岁以内婴幼儿，高热三到五天，体温骤降后出现玫瑰色斑丘疹，从躯干向四肢蔓延，一般不痒，一到两天自行消退。多数孩子精神状态良好，不需要特殊治疗，多喝水、注意休息即可。"),
    ("d7", "【内科】请问幼儿急疹一般要怎么护理？问：宝宝这两天一直发烧，今天烧退了身上起了很多红点，医生说是幼儿急疹，想问怎么护理。答：幼儿急疹不需要特殊用药，重点是补水、休息和观察。室内温度适宜，衣物宽松，避免捂热。皮疹不需要涂抹药膏，也不要抓挠。若出现持续高热不退、抽搐、精神萎靡、拒食等情况，需要及时就医。"),
    ("d8", "【内科】宝宝发热怎么办？问：儿子7个半月，4天前开始鼻塞流鼻涕，体温忽高忽低，最高38.7度，吃了退烧药能降下来，过几个小时又上去，需要去医院吗。答：七月龄婴儿发热，先看精神状态和吃奶情况。体温超过38.5度可按体重使用对乙酰氨基酚，两次用药间隔至少四小时，24小时不超过四次。少量多次喂水或奶，保持通风。若发热超过三天、出现呼吸急促、皮疹、抽搐、精神差，应及时就诊。"),
    ("d9", "【新生儿科】孩子反复高烧难退怎么办？问：孩子发烧8天，到医院做了血检、脑电图，医生说暂时看不出原因，反复高烧，退烧药效果不好，想问问还需要做什么检查。答：持续发热超过五天且退烧药效果差，需要警惕川崎病、EB病毒感染、尿路感染、风湿免疫性疾病等。建议完善血常规、CRP、血沉、尿常规、心脏彩超，必要时住院进一步检查。反复高热期间注意补液，记录体温曲线，供医生判断。"),
    ("d10", "【内科】孩子血小板高什么原因？问：我儿子九个月大发烧，病毒感冒咽喉有溃疡，住院六天，出院时查血小板500，第二天复查545，医生怀疑是川崎病，但又没有任何川崎病的症状，不知道是什么原因。答：感冒发热时血小板可反应性增高，建议治疗后复查。若血小板持续明显升高，需结合有无发热、皮疹、结膜充血等表现，排除川崎病。血小板增多症多数不影响健康，过高时可能增加血栓风险，需遵医嘱随访。"),
]


def one_call(url: str, docs: list[tuple[str, str]], timeout: float = 300) -> tuple[float, list[str]]:
    payload = {
        "query": QUERY,
        "documents": [{"id": i, "text": t} for i, t in docs],
        "top_k": 5,
    }
    t0 = time.perf_counter()
    r = requests.post(url, json=payload, timeout=timeout)
    elapsed = time.perf_counter() - t0
    r.raise_for_status()
    data = r.json()
    order = [x["id"] for x in data.get("results", [])]
    return elapsed, order


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--counts", default="10,6,4")
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()

    counts = [int(x) for x in args.counts.split(",") if x.strip()]
    print(f"URL: {args.url}")
    print(f"候选档位: {counts}，每档丢弃首次 + 重复 {args.repeat} 次\n")

    try:
        h = requests.get(args.url.replace("/rerank", "/health"), timeout=10).json()
        print(f"健康检查: {h}\n")
    except Exception as e:
        print(f"健康检查失败（继续测）: {e}\n")

    print("预热（2 篇）...")
    try:
        one_call(args.url, DOCS[:2])
    except Exception as e:
        print(f"预热失败: {e}")
        return 1

    for n in counts:
        docs = DOCS[:n]
        try:
            one_call(args.url, docs)  # 丢弃首次
        except Exception as e:
            print(f"候选 {n}: 首次调用失败 {e}")
            continue

        times = []
        last_order = []
        for _ in range(args.repeat):
            elapsed, order = one_call(args.url, docs)
            times.append(elapsed)
            last_order = order

        mean = statistics.mean(times)
        med = statistics.median(times)
        print(f"候选 {n:2d} 篇 | 平均 {mean:6.2f}s | 中位 {med:6.2f}s | "
              f"单篇 {mean / n:5.2f}s | 各次 {[round(t, 2) for t in times]}")
        print(f"            top5 顺序: {last_order}\n")

    print("说明：单篇耗时若基本恒定，说明耗时由候选数线性决定；")
    print("      若候选 4 篇仍接近 32s，说明有固定开销（模型加载/排队）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
