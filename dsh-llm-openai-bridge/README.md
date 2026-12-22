# DSH 本机模型桥

给本机程序（DSH Skydive、MiniSkydive）提供一个 OpenAI 兼容地址 `http://127.0.0.1:8791/v1`。只接受本机连接，并要求桥自己的随机口令。

## 能选的模型

- `deepseek-flash`：默认，走 DSH 里登录的 DeepSeek 账号。对应 DeepSeek-V4.1-Flash-1214。
- `提供方/模型`：DSH 里已有、支持看图的其他模型。
- `routes` 里自己添加的 OpenAI 兼容接口。

请求了不存在的模型名会得到 404，不会悄悄换成别的模型。

## 添加一个模型

编辑 `C:\Users\<你>\.dsh\profiles\desktop\cordis.patch.yml`，先备份，再加入：

```yaml
- id: llm-openai-bridge
  config:
    routes:
      - id: deepseek-api            # 在浮条设置里看到和选择的名字
        label: DeepSeek 官方接口
        baseURL: https://api.deepseek.com
        model: deepseek-flash
        apiKeyEnv: DEEPSEEK_API_KEY  # 只写环境变量的名字，不要写密钥
      - id: my-vision
        baseURL: https://example.com/v1
        model: some-vision-model
        apiKeyEnv: MY_VISION_KEY
        contextWindow: 128000        # 可选
        reasoning: false             # 可选，推理模型填 true
```

`routes` 会整体替换默认列表，所以要保留的条目都写上。然后在 Windows「编辑账户的环境变量」里新建对应变量并填入密钥，完全退出并重新打开 DSH NEXT。没填密钥的模型会显示「未配置密钥」。

规则：远程地址必须是 https；只有本机服务可以用 http；配置里写了密钥字段会直接报错，避免密钥进入备份。日志不记录密钥和对话内容。

验证：`node --test test/*.test.js`。
