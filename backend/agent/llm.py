def ask(system_prompt, user_message, max_tokens=500 , groq_client=None):
    response = groq_client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_message}],
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content