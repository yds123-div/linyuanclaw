/**
 * main.js → main.jsc 字节码编译脚本
 *
 * 用法: npx electron compile-bytecode.js  或  node compile-bytecode.js
 * 原理: bytenode 使用 Electron 的 V8 引擎编译，确保字节码版本兼容
 *       - 如果已在 Electron 中运行（build.bat），直接使用当前 V8 引擎
 *       - 如果用 Node.js 运行，自动启动 Electron 子进程来编译
 *
 * 注意: 仅在构建打包时调用，开发环境不需要此文件
 */
const bytenode = require('bytenode');
const fs = require('fs');
const path = require('path');

const mainJs = path.join(__dirname, 'main.js');
const mainJsc = path.join(__dirname, 'main.jsc');

if (!fs.existsSync(mainJs)) {
  console.error('[Bytecode] main.js not found');
  process.exit(1);
}

console.log(`[Bytecode] Compiling main.js -> main.jsc (V8 engine: ${process.versions.electron ? 'Electron' : 'Node.js'})...`);

(async () => {
  try {
    const startTime = Date.now();

    // 如果已经在 Electron 中运行（build.bat 调用），直接用当前 V8 编译
    // 如果在 Node.js 中运行，bytenode 会自动启动 Electron 子进程编译
    const alreadyInElectron = !!process.versions.electron;

    await bytenode.compileFile({
      filename: mainJs,
      output: mainJsc,
      electron: !alreadyInElectron,  // 已在 Electron 中则不需要再启动
      compileAsModule: true,
    });

    if (!fs.existsSync(mainJsc)) {
      throw new Error('main.jsc was not created');
    }

    const jsSize = fs.statSync(mainJs).size;
    const jscSize = fs.statSync(mainJsc).size;
    const elapsed = Date.now() - startTime;

    console.log(`[Bytecode] OK  main.js (${(jsSize / 1024).toFixed(1)} KB) -> main.jsc (${(jscSize / 1024).toFixed(1)} KB)  [${elapsed}ms]`);
  } catch (err) {
    console.error(`[Bytecode] FAILED: ${err.message}`);
    if (err.stderr) console.error(err.stderr);
    process.exit(1);
  }
})();
