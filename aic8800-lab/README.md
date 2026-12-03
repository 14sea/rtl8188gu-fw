# aic8800-lab

AIC8800DC (`2604:0013`) 独立 Flash-XIP AP + lwIP 实验固件与主机侧辅助脚本。

详细进度、实现原理、已验证项与当前阻塞说明见：[`docs/AIC8800DC_STATUS.md`](../docs/AIC8800DC_STATUS.md)。

## 构建与审计

```bash
cd aic8800-lab/fw
make clean && make -j4
./audit.sh build/aic_fw_xip.elf
```
