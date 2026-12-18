# vision-based-rgp-devcontainer

Devcontainer-alapú fejlesztői környezet a **Gépi látás alapú robotikai
megfogási probléma vizsgálata** című, a BME 5G Laborjában készült
diplomamunkához.

A megvalósított rendszer célja a robotkar környezetében elhelyezett
tárgyak felismerése, a lehetséges megfogási pózok meghatározása,
valamint a tárgyak automatikus megfogása és elemelése.

A rendszer az objektumdetektáláshoz YOLO modellt, a megfogási pózok
becsléséhez a Grasp Pose Detection (GPD) algoritmust, a mozgástervezéshez
és a végrehajtáshoz pedig a MoveIt 2 keretrendszert használja.

## Hardveres környezet

- Universal Robots UR5e robotkar
- OnRobot RG2 kétujjas párhuzamos megfogó
- Intel RealSense D435i RGB-D kamera

## Szoftveres környezet

- ROS 2 Kilted Kaiju
- MoveIt 2 és MoveItPy
- Ultralytics YOLO
- Grasp Pose Detection (GPD)
- Point Cloud Library (PCL)
- RealSense SDK és ROS 2 wrapper
- RViz2
- Docker és Visual Studio Code Dev Containers

## Kapcsolódó repozitóriumok

A fejlesztői környezet létrehozásakor a szükséges repozitóriumok
automatikusan klónozásra kerülnek a `bme-5g-dev` ágról.

| Repozitórium                                                                                     | Szerepe                                                               |
| ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| [dgl_ros](https://github.com/tecsizsv/dgl_ros/tree/bme-5g-dev)                                   | Objektumdetektálás, megfogásbecslés és a megfogási folyamat vezérlése |
| [gpd](https://github.com/tecsizsv/gpd/tree/bme-5g-dev)                                           | Megfogási pózok becslése pontfelhő alapján                            |
| [UR_OnRobot_ROS2](https://github.com/tecsizsv/UR_OnRobot_ROS2/tree/bme-5g-dev)                   | A robotkar és a megfogó integrációja, MoveIt 2 konfiguráció           |
| [OnRobot_ROS2_Description](https://github.com/tecsizsv/OnRobot_ROS2_Description/tree/bme-5g-dev) | A megfogó robotmodellje                                               |
| [OnRobot_ROS2_Driver](https://github.com/tecsizsv/OnRobot_ROS2_Driver/tree/bme-5g-dev)           | A megfogó vezérlése                                                   |

## A fejlesztői környezet telepítése

### Előfeltételek

- Docker
- Visual Studio Code
- Dev Containers bővítmény
- NVIDIA GPU és a konténeres GPU-hozzáféréshez szükséges
  NVIDIA Container Toolkit az alapértelmezett konfiguráció használatához

### A repozitórium klónozása

```bash
git clone https://github.com/tecsizsv/vision-based-rgp-devcontainer.git
cd vision-based-rgp-devcontainer
code .
```

A Visual Studio Code parancspalettáján válaszd ki a
**Dev Containers: Rebuild and Reopen in Container** parancsot.

A konténer létrehozását követően automatikusan lefut a
`.devcontainer/setup.sh` szkript, amely klónozza a szükséges
repozitóriumokat, telepíti a függőségeket és lefordítja a csomagokat.

Szükség esetén a telepítés manuálisan is elindítható a konténeren belül,
a munkakönyvtár gyökeréből.

```bash
bash .devcontainer/setup.sh
```

A csomagok ismételt fordításához:

```bash
bash scripts/build.sh
source install/setup.bash
```

## A rendszer konfigurálása

A rendszer főbb paraméterei az alábbi fájlban módosíthatók:

`src/dgl_ros/dgl_ros_pipeline/config/pipeline_params.yaml`

| Paraméter                | Jelentés                                                              |
| ------------------------ | --------------------------------------------------------------------- |
| `camera_base_tf`         | A kamera helyzete és orientációja a világ-koordináta-rendszerben      |
| `z_min`, `z_max`         | A keresési munkatér függőleges határai                                |
| `margin`                 | A keresési munkatér vízszintes irányú kiterjesztése                   |
| `table_pos`, `table_dim` | Az asztal helyzete és méretei                                         |
| `lift_height`            | A tárgy elemelésének magassága                                        |
| `run_moveit`             | A mozgástervezés és végrehajtás engedélyezése a megfogási folyamatban |
| `use_yolo`               | A YOLO-alapú objektumdetektálás engedélyezése                         |
| `model`                  | Az objektumdetektáláshoz használt modell                              |
| `device`                 | Az objektumdetektáláshoz használt számítási eszköz                    |
| `enable_file_logging`    | A mérési adatok fájlba történő naplózásának engedélyezése             |

Az alapértelmezett objektumdetektáló modell a `yolo26m-objv1-150.pt`.
A modellnek az Ultralytics számára elérhetőnek kell lennie.
Szükség esetén a modellfájl elérési útja a `model` paraméterben
adható meg.

A GPD algoritmus konfigurációs fájlja:

`src/dgl_ros/dgl_ros_models/config/gpd_config.yaml`

## A rendszer indítása

### 1. A robotkar előkészítése

Szimuláció esetén az URSim a hosztgépen, a repozitórium
gyökérkönyvtárából indítható.

```bash
bash ursim/ursim.sh
```

A szimulált tanítópanel a terminálban megjelenő címen érhető el.
A tanítópanelen be kell tölteni az External Control programot,
majd inicializálni kell a robotkart.

A szimulációhoz tartozó programfájl:

`ursim/programs/external_control.urp`

Valós robotkar használata esetén a megfelelő External Control
programot a fizikai tanítópanelen kell előkészíteni.

### 2. A robotkar és a megfogó meghajtóprogramjának indítása

Az alábbi parancsokat a fejlesztői konténerben kell kiadni.

**URSim használata esetén:**

```bash
ros2 launch ur_onrobot_control start_robot.launch.py \
    ur_type:=ur5e onrobot_type:=rg2 robot_ip:=192.168.56.101 \
    use_fake_hardware:=false use_fake_gripper:=true launch_rviz:=false
```

**Valós robotkar használata esetén:**

```bash
ros2 launch ur_onrobot_control start_robot.launch.py \
    ur_type:=ur5e onrobot_type:=rg2 robot_ip:=<robot_ip> \
    use_fake_hardware:=false use_fake_gripper:=false launch_rviz:=false
```

A `<robot_ip>` helyére a robotkar IP-címét kell megadni.

A meghajtóprogram elindítását követően a tanítópanelen
el kell indítani az External Control programot.

### 3. A megfogási folyamat indítása

A megfogási folyamat egy új terminálban indítható.

**Valós kamera használata esetén:**

```bash
ros2 launch dgl_ros_pipeline grasp_cycle.launch.py
```

**Korábban rögzített rosbag visszajátszása esetén:**

```bash
ros2 launch dgl_ros_pipeline grasp_cycle.launch.py \
    use_bag:=true rosbag:=mug_white_p2
```

A visszajátszáshoz a felvétel könyvtárát a munkakönyvtár
`rosbags/` könyvtárában kell elhelyezni. A rosbag felvételek
nem részei a repozitóriumnak.

A launch fájl indítja el többek között az objektumdetektálásért,
a megfogásbecslésért és a megfogási folyamat vezérléséért felelős
ROS 2 node-okat, valamint a MoveIt 2 és az RViz2 komponenseit.

Az alapértelmezett konfigurációban a `run_moveit` paraméter értéke
`false`, így a megfogási pózok becslése a robot mozgatása nélkül
vizsgálható. A teljes megfogási folyamat végrehajtásához a paraméter
értékét `true`-ra kell állítani.

> **Figyelem:** Valós robotkar használata előtt ellenőrizni kell
> a kamera transzformációját, a tervezési környezetben szereplő
> ütközési objektumokat és a robot munkaterét. A konfigurációban
> szereplő geometriai paraméterek az alkalmazott mérési
> elrendezéshez tartoznak.