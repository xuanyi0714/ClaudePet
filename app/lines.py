"""Fixed lines (from docs/action_design.md).  The pet addresses the user as "你"."""

ACTION_LINES = {
    "book_roof": "书页小屋顶，遮一遮刚刚好。",
    "flower_pinwheel": "转呀转，转出一点好心情。",
    "bookmark_fishing": "钓到一个问号！先存着，等会儿问你。",
    "blow_dust": "呼——这本书好久没翻了呢。",
    "book_stack": "三本书，一点都不晃……大概。",
    "paper_crane": "折好啦，它说想在你桌上待一会儿。",
    "tidy_skirt": "裙摆皱了，整理一下再陪你。",
    "hide_behind_book": "嗯？是在叫我吗？",
    "skirt_twirl": "这条裙子转起来像一朵花，对吧？",
    "sunflower_stamp": "盖章：今天的你也很棒。",
    "knock_screen": "咚咚——再戳我就把你记进书里了。",
    "happy_flower": "嘿嘿……小花说它很喜欢。",
    "receive_letter": "收到！我先看看你想要什么。",
    "thinking_stars": "让我想一想……",
    "page_stream": "这些文件我一页一页过一遍。",
    "cut_and_paste": "剪一下，贴一下，这里就改好啦。",
    "crank_gears": "命令跑起来啦，我在旁边守着。",
    "work_typewriter": "命令交给我，噼里啪啦敲进去！",
    "work_think_sway": "嗯……让我晃一晃，想一想。",
    "work_page_flip": "这些文件我一页一页翻给你看。",
    "work_quill_write": "改这里，再改这里……马上就好。",
    "paper_helpers": "小帮手们，分头去查吧！",
    "question_sign": "这一步需要你点个头～",
    "compress_booklet": "把长长的记忆，压成一本小笔记。",
    "spilled_ink": "呀，出了点小岔子，我再试试。",
    "book_bloom": "完成啦！这一页可以合上了。",
    "pocket_watch": "额度我帮你看过了～",
    "watch_panic": "额度快见底了，省着点用哦。",
    "drag_loop": "哇，要带我去哪儿？",
    "dizzy": "世界在转……书页也在转……",
    "landing_float": "平安着陆～",
    "morning_light": "早上好，今天想先做哪件事？",
    "lamp_reminder": "已经很晚了，记得早点休息。",
}

RANDOM_LINES = [
    "我在这儿，有需要就叫我。",
    "喝口水吧，书和代码都不会跑掉。",
    "一页一页来，总能做完的。",
    "哪里没说清楚，直接告诉我就好。",
    "我不确定的事，会老实告诉你。",
    "坐太久啦，起来活动一下再继续。",
    "书签夹在这里，回来接着看。",
    "你刚才那个想法，挺好的。",
    "今天的太阳花，开得刚刚好。",
    "慢一点也没关系，做对更重要。",
    "有我在，复杂的事也能拆成小事。",
    "刚才那段改动，我还记得哦。",
]

# short replies when the pet is busy and you poke her (no action interrupt)
BUSY_POKES = [
    "等我做完这个～",
    "在忙呢，马上就好。",
    "嗯嗯，我听见啦。",
]

STATUS_TEXT = {
    "idle": "在旁边待命",
    "prompt": "收到新任务",
    "thinking": "思考中",
    "writing": "整理回答",
    "read": "翻阅文件",
    "edit": "修改文件",
    "run": "执行命令",
    "agent": "派出小帮手",
    "ask": "等你确认",
    "compact": "压缩上下文",
    "error": "出了点岔子",
    "retry": "网络重连中",
    "done": "完成啦",
    "web": "查阅网页",
}

# said the moment a drag turns into a shake (she gets dizzy after landing)
SHAKE_LINES = [
    "哇哇哇——你别晃啦！",
    "停、停一下……眼前全是星星……",
    "你是在摇签筒吗？！",
    "书要掉啦——别晃别晃！",
]
