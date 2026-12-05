# 工作动作第二版 · 视频提示词

旧的工作动作里，她身体几乎不动，只有道具在动（旁边的小齿轮、头顶的星星、只打开一点的书）。这一版的 4 个动作要她**整个上半身都忙起来**，参考白龙敲电脑、Gemini 玩魔方的那种幅度。

| 编号 | 动作 | 替换 | 什么时候播 |
|---|---|---|---|
| W1 | 打字机 | 18 手摇齿轮 | Claude 在执行命令 |
| W2 | 晃着想事情 | 15 三点星芒 | Claude 在思考 |
| W3 | 埋头翻书 | 16 纸页流水 | Claude 在读文件、查资料 |
| W4 | 羽毛笔奋笔疾书 | 17 剪剪贴贴 | Claude 在改代码 |

每条视频都分三段：开头约 1.5 秒进入动作，中间约 5 秒用**同一个节奏一直重复**的忙碌动作，最后约 1.5 秒收回待机。桌宠工作时会一直循环中间那段，所以中间节奏越均匀越好。

## 怎么生成（和之前一样）

- **首帧图和尾帧图**都用：`G:\Agent工作交接处\图片备份\Claude桌宠_待机基准.png`
- **补充参考图**（工具支持多张参考图时才用）：`G:\Agent工作交接处\图片备份\Claude桌宠_角色设定稿.png`
- **画幅**：竖版 9:16，1080p
- **时长**：8 秒
- **声音**：不用管
- 每条可以多生成一两次，挑最好的。

**遇到这些情况直接重生成：**
- 背景变色，或者出现地面、阴影、光晕
- 镜头移动或缩放
- 人物或道具出了画面
- 衣服、发型、发饰的样子变了
- 手指数量明显不对
- 中间那段动作忽快忽慢、或者只做了一下就停了

## 存放与命名

生成好的视频放进 `G:\Claudecode\ClaudePet\video_requests\work_v2\`，文件名用英文：

- W1 → `w1_typewriter.mp4`
- W2 → `w2_think_sway.mp4`
- W3 → `w3_page_flip.mp4`
- W4 → `w4_quill_write.mp4`

都放好后告诉我，我来抠图、找循环点、接进桌宠。

---

### W1 打字机（执行命令）
```
A small cream-and-orange retro typewriter pops into the air in front of the chibi girl at chest height with a small cartoon pop, and stays floating at the same spot. She lays her book flat on top of the typewriter, then leans forward and types fast with both hands. Her shoulders and head bob to the typing rhythm and her long orange hair bounces with every keystroke. Every second or so she pushes the carriage-return lever with a big swing of her arm, and a short strip of paper covered in squiggly orange lines rolls up out of the typewriter. The typing keeps one steady, lively rhythm and repeats the same motion cycle for about five seconds. Then she picks her book back up, the typewriter disappears with a small cartoon pop, and she hugs her book again. Big, lively upper-body motion, but her feet stay in place. The typewriter stays fully inside the frame and never covers her face. The paper shows only squiggly lines, no real letters. Locked-off static camera, no zoom or pan. Keep the solid flat blue background (#2F6BFF) unchanged for the whole clip: no floor, no shadow, no glow on the background. Same chibi character and outfit as the reference image, clean dark-brown outlines. Full body stays inside the frame. Starts and ends in exactly the same standing pose as the reference image. Effects are cartoon-style with outlines, not glowing haze. No text, no talking.
```

### W2 晃着想事情（思考）
```
The chibi girl hugs her book with one arm and takes out a short orange pencil with the other hand. She taps the pencil against her chin and rocks her whole body slowly from side to side on her heels like a metronome, her head tilting with each sway and her eyes looking up thoughtfully. Her long hair and skirt swing with the sway. A small white cartoon thought cloud with a dark outline floats above her head, and three orange dots inside it light up one after another, again and again. The swaying keeps one steady rhythm and repeats the same motion cycle for about five seconds. Then the thought cloud pops with a small cartoon pop, she brightens with a quick nod as if she has the answer, puts the pencil away and hugs her book again. Big, clear whole-body swaying, but her feet stay in place. The thought cloud stays fully inside the frame. Locked-off static camera, no zoom or pan. Keep the solid flat blue background (#2F6BFF) unchanged for the whole clip: no floor, no shadow, no glow on the background. Same chibi character and outfit as the reference image, clean dark-brown outlines. Full body stays inside the frame. Starts and ends in exactly the same standing pose as the reference image. Effects are cartoon-style with outlines, not glowing haze. No text, no talking.
```

### W3 埋头翻书（读文件、查资料）
```
The chibi girl opens her book wide with both hands and holds it up at chest height, leaning in close with eager, focused eyes. She reads fast: her head moves left and right following the lines, she nods along, and every second or so she flips a page with a big sweeping motion of her hand, the page fanning up and over. Her upper body leans and bobs with the reading rhythm and her long hair sways. The pages show only squiggly orange lines, no real letters. The reading and page-flipping keep one steady rhythm and repeat the same motion cycle for about five seconds. Then she closes the book with a satisfied little smile and hugs it to her chest again. Her face stays visible above the book the whole time. Big, lively upper-body motion, but her feet stay in place. Pages stay attached to the book and never fly away. Locked-off static camera, no zoom or pan. Keep the solid flat blue background (#2F6BFF) unchanged for the whole clip: no floor, no shadow, no glow on the background. Same chibi character and outfit as the reference image, clean dark-brown outlines. Full body stays inside the frame. Starts and ends in exactly the same standing pose as the reference image. No text, no talking.
```

### W4 羽毛笔奋笔疾书（改代码）
```
A big orange quill pen pops into the chibi girl's hand with a small cartoon pop. She opens her book on her other forearm and writes quickly with big, energetic strokes: her whole writing arm swings, her body sways with every stroke, and her head follows the pen. Now and then she crosses something out with a quick zigzag and writes again. Lines of squiggly orange handwriting appear on the page, no real letters. The writing keeps one steady, lively rhythm and repeats the same motion cycle for about five seconds. Then she blows on the page once, the quill disappears with a small cartoon pop, and she closes the book and hugs it to her chest again. Big, lively upper-body motion, but her feet stay in place. The quill and book stay fully inside the frame. Locked-off static camera, no zoom or pan. Keep the solid flat blue background (#2F6BFF) unchanged for the whole clip: no floor, no shadow, no glow on the background. Same chibi character and outfit as the reference image, clean dark-brown outlines. Full body stays inside the frame. Starts and ends in exactly the same standing pose as the reference image. Effects are cartoon-style with outlines, not glowing haze, no ink splashes. No text, no talking.
```
