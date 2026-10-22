/**
 * Electron 主进程加载器
 * 直接加载 main.js（源码模式）
 * 注：V8 字节码 (main.jsc) 在不同 Electron 版本间不兼容，
 *     旧版字节码会导致新代码不执行，因此改为直接用源码。
 */
require('./main.js');
