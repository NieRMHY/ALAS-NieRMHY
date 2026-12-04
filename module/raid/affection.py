"""共斗刷好感处理器，在突袭活动中通过沉船快速积累舰船好感度。

与连战刷好感（coalition_scuttle）同构：牺牲一侧舰船让战斗快速以 D 评价结束，
好感按出击次数 +1/16 累加且与胜负无关，共斗无门票、D 评价不扣心情，
是消耗最低的刷好感场景。支持刷前排好感（牺牲旗舰位）与刷后排好感（牺牲前排）。

共斗编队按难度独立保存，因此支持双线刷法：一队用普通难度、二队用困难难度
（或其他组合），两条线各绑一组心情追踪，心情不足的线自动跳过另一线继续。
"""

from module.config.time_source import now as current_time
from module.exception import ScriptEnd, ScriptError
from module.logger import logger
from module.notify import handle_notify, notify_title
from module.raid.scuttle import RaidScuttleRun

# 每次出击好感增量：1/16，MVP 双倍不计（刷好感不追求 MVP）
AFFECTION_PER_SORTIE = 0.0625
# 出击时心情低于该值不累计好感，与连战刷好感保持一致
AFFECTION_EMOTION_MIN = 40
# 真胜利判定的石油扣减阈值：困难图胜利扣 25 油，D 评价仅扣水面船数（<=6），中间无重叠
OIL_WIN_THRESHOLD = 10


class RaidAffectionRun(RaidScuttleRun):
    """共斗刷好感主循环，牺牲一侧舰船速刷 D 评价，为目标侧累计好感。"""

    # Add by MHY, 好感任务复用沉船基类，但保留自身战斗行为：准备页不再额外确认自律关闭、
    # 潜艇按用户配置召唤、武器释放仍由本类的沉船专用实现统一关闭，EX 照旧强制召唤潜艇。
    combat_submarine_auto_call = False
    combat_switch_to_manual_allowed = True
    combat_weapon_release_disabled_modes = ()
    raid_force_ex_submarine = True

    # Add by MHY, 上场评价为正常结算待石油校验，及上场前石油值
    _pending_normal_end = False
    _oil_prev = None
    # 上场出击的线标签（如 hard/normal），用于真胜利通知与日志
    _last_line_label = ''
    # Modify by MHY, 上游简化 scuttle 后不再自带该标记，本地石油校验仍依赖：
    # 结算走父类（非D评价）时置位，run() 读它暂存待下场扣油校验真伪
    triggered_normal_end = False

    # Add by MHY, 计数器按线拆分：两队独立编队各自的进度
    def _counter_key(self, fleet_index, target):
        """返回线的好感计数器配置键，按线拆分互不干扰。"""
        side = 'Vanguard' if target == 'vanguard' else 'Main'
        return f'Fleet{fleet_index}{side}Affection'

    def _line_full(self, fleet_index, target):
        """线的目标侧计数器是否已满 100。"""
        return float(getattr(self.config, f'RaidAffection_{self._counter_key(fleet_index, target)}') or 0) >= 100

    def _lines(self):
        """返回启用的刷取线列表，每条线为 (难度, 目标键, 舰队编号, 标签)。

        一队绑定 Raid.Mode 与 RaidAffection.Target，心情追踪舰队 1；
        二队由 Fleet2Enable 启用，绑定 Fleet2Mode/Fleet2Target，心情追踪舰队 2。
        """
        candidates = [
            (self.config.Raid_Mode, self.config.RaidAffection_Target, 1, self.config.Raid_Mode),
        ]
        if self.config.RaidAffection_Fleet2Enable:
            candidates.append((
                self.config.RaidAffection_Fleet2Mode,
                self.config.RaidAffection_Fleet2Target,
                2,
                f'{self.config.RaidAffection_Fleet2Mode}二队',
            ))
        # 目标侧已满 100 的线剔除，全部剔除时由 check_affection_stop 停任务
        return [line for line in candidates if not self._line_full(line[2], line[1])]

    def _line_emotion_ready(self, fleet_index):
        """预检线的心情是否可支撑一场出击（出击后仍不低于控制阈值与好感门槛）。

        判定与 emotion.check_reduce 对齐：恢复下限扣除本场消耗后仍需
        不低于 max(好感门槛, 控制阈值)，否则该线跳过换另一线。
        不做等待与延迟，仅用于双线间的切换决策。
        """
        # Modify by MHY, 公共模式复用共享账本，独立模式保持双线各自记账。
        fleet = self.emotion.public_fleet if self.emotion.using_public else self.emotion.fleets[fleet_index - 1]
        if not self.emotion.is_calculate:
            return True
        threshold = max(AFFECTION_EMOTION_MIN, fleet.limit)
        # Modify by MHY, 沿用新版恢复下限与旧存档迁移，不能用显示中间值授权出击。
        return fleet.get_recovered(threshold - fleet.limit + self.emotion.reduce_per_battle) <= current_time()

    def _line_recovered(self, fleet_index):
        """计算线的心情恢复到可出击阈值的时间。"""
        # Modify by MHY, 公共模式复用共享账本，独立模式保持双线各自记账。
        fleet = self.emotion.public_fleet if self.emotion.using_public else self.emotion.fleets[fleet_index - 1]
        threshold = max(AFFECTION_EMOTION_MIN, fleet.limit) + self.emotion.reduce_per_battle
        return fleet.get_recovered(threshold - fleet.limit)

    # Add by MHY, 刷好感的产出是好感不是 PT，PT 上限误触发会批量禁用活动任务中断好感积累
    def event_pt_limit_triggered(self):
        return False

    # Add by MHY, 手操牺牲流程绝不释放鱼雷/空袭，否则会击沉来撞的自爆船破坏沉船节奏
    def handle_combat_weapon_release(self):
        return False

    # Modify by MHY, 重写 raid_execute_once：二队出击时心情扣减挂到舰队2，
    # 基类的 override 会把 FleetOrder 强制回舰队1，导致二队误判心情不足
    def raid_execute_once(self, mode, raid, fleet_index=1):
        """执行一次突袭战斗，心情检查与扣减挂在出击线绑定的舰队上。

        Args:
            mode (str): 难度模式。
            raid (str): 突袭活动名称。
            fleet_index (int): 出击线绑定的舰队编号，1 或 2。

        Pages:
            in: page_raid
            out: page_raid
        """
        logger.hr('突袭执行')
        fleet_order = 'fleet1_all_fleet2_standby' if fleet_index == 1 else 'fleet1_standby_fleet2_all'
        self.config.override(
            Campaign_Name=f'{raid}_{mode}',
            Campaign_UseAutoSearch=False,
            Fleet_FleetOrder=fleet_order,
        )

        if mode == 'ex':
            backup = self.config.temporary(
                Submarine_Fleet=1,
                Submarine_Mode='every_combat'
            )

        self.emotion.check_reduce(1)

        self.raid_enter(mode=mode, raid=raid)
        # Modify by MHY, 不再做战斗内自律切换（皮肤模板失配误识别率高），
        # 战斗模式由用户在 Fleet 组单独配置（如手动模式+藏角），互不干扰
        self.combat(balance_hp=False,
                    expected_end=self.raid_expected_end, fleet_index=fleet_index)

        if mode == 'ex':
            backup.recover()

        logger.hr('突袭结束')

    def _affection_add(self, fleet_index, target):
        """战斗结束后为线的目标侧累计好感。

        出击时心情低于 40 不计；计数写回配置自动持久化，
        计数器按线拆分，两队进度互不干扰。
        """
        # Modify by MHY, 公共模式复用共享账本，独立模式保持双线各自记账。
        fleet = self.emotion.public_fleet if self.emotion.using_public else self.emotion.fleets[fleet_index - 1]
        # Add by MHY, 无视模式仍按出击累计好感，门槛读取配置值，不要求恢复相位。
        start_emotion = fleet.lower + self.emotion.reduce_per_battle if self.emotion.is_calculate else fleet.value
        if start_emotion < AFFECTION_EMOTION_MIN:
            logger.info(f'[共斗好感] 出击时心情不足{AFFECTION_EMOTION_MIN}，不计好感')
            return
        key = self._counter_key(fleet_index, target)
        current = float(getattr(self.config, f'RaidAffection_{key}') or 0)
        new = min(round(current + AFFECTION_PER_SORTIE, 4), 100.0)
        setattr(self.config, f'RaidAffection_{key}', new)
        side = '前排' if target == 'vanguard' else '后排'
        logger.attr(f'共斗好感-{"" if fleet_index == 1 else "二队"}{side}', f'{new:.4f}/100')

    def check_affection_stop(self):
        """所有启用线的目标侧计数器均满 100 时禁用任务并发通知。

        单条线满 100 时该线被 _lines 剔除，其余线继续刷取。
        """
        enabled = [
            (self.config.Raid_Mode, self.config.RaidAffection_Target, 1),
        ]
        if self.config.RaidAffection_Fleet2Enable:
            enabled.append((
                self.config.RaidAffection_Fleet2Mode,
                self.config.RaidAffection_Fleet2Target,
                2,
            ))
        if not all(self._line_full(f, t) for _, t, f in enabled):
            return
        logger.hr('共斗好感已满，停止刷好感任务')
        detail = '，'.join(
            f'{"一队" if f == 1 else "二队"}{"前排" if t == "vanguard" else "后排"}'
            f'{float(getattr(self.config, f"RaidAffection_{self._counter_key(f, t)}") or 0):.2f}'
            for _, t, f in enabled
        )
        logger.info(detail)
        self.config.Scheduler_Enable = False
        handle_notify(
            self.config.Error_OnePushConfig,
            title=notify_title(self.config.config_name, '好感', '共斗已满，任务暂停'),
            content=f'<{self.config.config_name}> {detail}，共斗刷好感已暂停',
        )
        self.config.task_stop()

    def run(self, name='', mode='', total=0):
        """
        运行共斗刷好感主循环，心情驱动地在启用线之间切换。

        每条线使用独立难度与目标侧，心情不足的线自动跳过；
        所有线均不足时延迟任务到最早的恢复时间。战斗无论胜负
        均累计一次好感，真胜利仅发通知提醒。

        Args:
            name (str): 突袭活动名称，为空时从配置读取。
            mode (str): 忽略，由线的难度决定。
            total (int): 总运行次数上限，0 表示不限。
        """
        name = name if name else self.config.Campaign_Event
        if not name:
            raise ScriptError(f'RaidAffection arguments unfilled. name={name}')

        lines = self._lines()
        # 轮转游标：优先当前线的下一条，实现双线交替
        cursor = 0

        self.run_count = 0
        self.run_limit = self.config.StopCondition_RunCount
        while 1:
            if total and self.run_count == total:
                break
            if self.event_time_limit_triggered():
                self.config.task_stop()
            # Add by MHY, 好感满 100 暂停任务
            self.check_affection_stop()

            # Modify by MHY, 选线前按实际经过时间恢复心情并落盘：
            # update() 只在出击路径被调用，预检直接读配置值，
            # 任务延迟重跑后会读到冻结的旧值导致无限推迟
            # Modify by MHY, 公共账本也按实际时间推进，避免共享模式读取旧心情。
            self.emotion.update()
            self.emotion.record()

            # 心情驱动选线：从轮转起点扫描一周，跳过已满线，取第一条心情可用的线
            picked = None
            for offset in range(len(lines)):
                index = (cursor + offset) % len(lines)
                mode, target, fleet_index, label = lines[index]
                if self._line_full(fleet_index, target):
                    logger.info(f'[共斗好感] 线 {label} 好感已满，停刷该线')
                    continue
                if self._line_emotion_ready(fleet_index):
                    picked = (index, mode, target, fleet_index, label)
                    break
                logger.info(f'[共斗好感] 线 {label} 心情不足，跳过')

            if picked is None:
                recovered = min(self._line_recovered(f) for _, _, f, _ in lines)
                logger.info(f'[共斗好感] 所有线心情不足，延迟任务到 {recovered}')
                self.config.task_delay(target=recovered)
                break

            # Modify by MHY, 游标推进到下一条：两队可用时一把一把交替，心情消耗均衡
            _, mode, target, fleet_index, label = picked
            cursor = (picked[0] + 1) % len(lines)
            logger.hr(f'{name}_{label}', level=2)
            if self.config.StopCondition_RunCount > 0:
                logger.info(f'剩余次数: {self.config.StopCondition_RunCount}')
            else:
                logger.info(f'计数: {self.run_count}')

            if not self._raid_has_oil_icon:
                from module.ui.page import page_campaign_menu
                self.ui_ensure(page_campaign_menu)
                oil = self.get_oil()
                # Add by MHY, 石油校验：评价识别可能误判（如 D 误识别为 C），石油扣减不会骗人
                if self._pending_normal_end:
                    self._pending_normal_end = False
                    if self._oil_prev is not None and self._oil_prev - oil >= OIL_WIN_THRESHOLD:
                        oil_drop = self._oil_prev - oil
                        logger.info(f'[共斗好感] 石油校验: 上场为真胜利 (扣油 {oil_drop})，发通知提醒')
                        # Modify by MHY, 真胜利不换船，仅通知（牺牲侧阵容由用户自行管理）
                        handle_notify(
                            self.config.Error_OnePushConfig,
                            title=notify_title(self.config.config_name, '好感', '共斗意外胜利，请检查阵容'),
                            content=f'<{self.config.config_name}> 线 {self._last_line_label} '
                                    f'真胜利 (扣油 {oil_drop})，请检查牺牲侧白船阵容',
                        )
                    else:
                        oil_drop = self._oil_prev - oil if self._oil_prev is not None else '未知'
                        logger.info(f'[共斗好感] 石油校验: 上场评价误识别 (扣油 {oil_drop})，继续')
                self._oil_prev = oil
                if self.triggered_stop_condition(oil_check=True, coin_check=True):
                    break

            self.device.stuck_record_clear()
            self.device.click_record_clear()
            if not self.is_raid_rpg():
                from module.ui.page import page_raid
                self.ui_ensure(page_raid)
            else:
                from module.ui.page import page_rpg_stage
                self.ui_ensure(page_rpg_stage)
                self.raid_rpg_swipe()
            self.disable_event_on_raid()

            if mode == 'ex' and not self.is_raid_rpg():
                if not self.get_remain(mode):
                    logger.info(f'[共斗好感] 线 {label} 触发停止条件: EX模式突袭门票为零')
                    if self.config.task.command == 'RaidAffection':
                        with self.config.multi_set():
                            self.config.StopCondition_RunCount = 0
                            self.config.Scheduler_Enable = False
                    break

            self.device.stuck_record_clear()
            self.device.click_record_clear()
            try:
                self.raid_execute_once(mode=mode, raid=name, fleet_index=fleet_index)
            except ScriptEnd as e:
                logger.hr('脚本结束')
                logger.info(str(e))
                break

            self.run_count += 1
            if self.config.StopCondition_RunCount:
                self.config.StopCondition_RunCount -= 1

            # Modify by MHY, 正常结算标记由战斗入口重置，此处保留到油耗复核登记后再清零。
            # Add by MHY, 无论胜负，出击即累计好感
            self._affection_add(fleet_index, target)
            self._last_line_label = label

            # 评价为正常结算时暂存，待下场读油校验真伪后再决定是否提醒
            if self.triggered_normal_end:
                self.triggered_normal_end = False
                self._pending_normal_end = True

            if self.triggered_stop_condition():
                break
            if self.config.task_switched():
                self.config.task_stop()
