#include "buki.hpp"

#include <cstring>
#include <unordered_set>
#include <vector>

#ifdef BUKI_HAS_VULKAN
#include <vulkan/vulkan.h>
#endif

namespace buki {

VulkanCaps consultar_vulkan() {
    VulkanCaps caps{};
#ifdef BUKI_HAS_VULKAN
    VkApplicationInfo app{};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "Buki.cpp";
    app.applicationVersion = VK_MAKE_VERSION(1, 0, 0);
    app.pEngineName = "BukiEngine";
    app.engineVersion = VK_MAKE_VERSION(1, 0, 0);
    app.apiVersion = VK_API_VERSION_1_3;

    VkInstanceCreateInfo ci{};
    ci.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ci.pApplicationInfo = &app;

    VkInstance inst = VK_NULL_HANDLE;
    if (vkCreateInstance(&ci, nullptr, &inst) != VK_SUCCESS) {
        return caps;
    }

    uint32_t count = 0;
    vkEnumeratePhysicalDevices(inst, &count, nullptr);
    if (count > 0) {
        std::vector<VkPhysicalDevice> devs(count);
        vkEnumeratePhysicalDevices(inst, &count, devs.data());

        // Preferir GPU discreta (RTX 5060)
        VkPhysicalDevice elegido = devs[0];
        VkPhysicalDeviceProperties props{};
        for (auto dev : devs) {
            vkGetPhysicalDeviceProperties(dev, &props);
            if (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) {
                elegido = dev;
                break;
            }
        }
        vkGetPhysicalDeviceProperties(elegido, &props);
        caps.disponible = true;
        caps.gpu_nombre = props.deviceName;
        caps.api_version =
            std::to_string(VK_API_VERSION_MAJOR(props.apiVersion)) + "." +
            std::to_string(VK_API_VERSION_MINOR(props.apiVersion)) + "." +
            std::to_string(VK_API_VERSION_PATCH(props.apiVersion));

        uint32_t extCount = 0;
        vkEnumerateDeviceExtensionProperties(elegido, nullptr, &extCount, nullptr);
        std::vector<VkExtensionProperties> exts(extCount);
        vkEnumerateDeviceExtensionProperties(elegido, nullptr, &extCount, exts.data());
        std::unordered_set<std::string> set;
        for (const auto& e : exts) set.insert(e.extensionName);

        caps.khr_cooperative_matrix = set.count("VK_KHR_cooperative_matrix") > 0;
        caps.nv_cooperative_matrix2 = set.count("VK_NV_cooperative_matrix2") > 0;
        caps.external_memory_win32 = set.count("VK_KHR_external_memory_win32") > 0;
        caps.external_semaphore_win32 = set.count("VK_KHR_external_semaphore_win32") > 0;
        caps.shader_float16_int8 = set.count("VK_KHR_shader_float16_int8") > 0;
        caps.shader_bfloat16 = set.count("VK_KHR_shader_bfloat16") > 0;
    }

    vkDestroyInstance(inst, nullptr);
#endif
    return caps;
}

} // namespace buki
